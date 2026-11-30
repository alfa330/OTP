import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import axios from 'axios';
import {
  ArrowDownUp,
  ChevronDown,
  Gavel,
  GripVertical,
  LockKeyhole,
  Plus,
  Redo2,
  RefreshCw,
  RotateCcw,
  Save,
  SlidersHorizontal,
  Trash2,
  Undo2,
  Wand2,
} from 'lucide-react';
import useIsMobileShell from '../common/useIsMobileShell';
import MobileActionSheet from '../common/MobileActionSheet';
import { IosModal, IosSegmented, IosToggle } from '../ui/ios';
import {
  RF_PHONE_BUTTON,
  RfPhoneCalendar,
  RfPhoneDayStrip,
  RfPhoneEmpty,
  RfPhoneGroup,
  RfPhoneGroupAction,
  RfPhoneNote,
  RfPhonePeriodStepper,
  RfPhoneRow,
  RfPhoneSection,
  RfPhoneSelectRow,
  RfPhoneTiles,
  RfPhoneToggleRow,
  useRfPhoneLastPresent,
} from './ResourceFteMobile';
import {
  formatPhoneDayTitle,
  formatPhoneRange,
  formatPhoneShortDate,
  formatPhoneWeekday,
  phoneMinutesToClock,
  phoneShiftEditRange,
} from './resourceFtePhone';

const TEMPLATE_STORAGE_KEY = 'otp_resource_schedule_templates_v1';
const SNAP_MINUTES = 30;
const MIN_SHIFT_MINUTES = 60;
const MAX_SHIFT_END_MINUTES = 32 * 60;

const fteFormatter = new Intl.NumberFormat('ru-RU', {
  maximumFractionDigits: 1,
});

const FTE_EPSILON = 0.001;

const formatNumber = (value, digits = 1) =>
  new Intl.NumberFormat('ru-RU', {
    maximumFractionDigits: digits,
    minimumFractionDigits: digits,
  }).format(Number(value || 0));

const formatFte = (value) => fteFormatter.format(Number(value || 0));

const clamp = (value, min, max) => Math.max(min, Math.min(max, value));

const parseIsoDate = (value) => {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(value || ''));
  if (!match) return null;
  const date = new Date(Number(match[1]), Number(match[2]) - 1, Number(match[3]));
  if (Number.isNaN(date.getTime())) return null;
  return date;
};

const formatIsoDate = (date) => (
  `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`
);

const addIsoDays = (value, amount) => {
  const date = parseIsoDate(value);
  if (!date) return '';
  date.setDate(date.getDate() + Number(amount || 0));
  return formatIsoDate(date);
};

const snapMinutes = (value) => Math.round(Number(value || 0) / SNAP_MINUTES) * SNAP_MINUTES;

const roundMathFte = (value) => Math.round((Math.max(0, Number(value || 0)) + Number.EPSILON) * 2) / 2;

const mixColor = (from, to, ratio) => {
  const amount = clamp(Number(ratio || 0), 0, 1);
  return from.map((channel, index) => Math.round(channel + (to[index] - channel) * amount));
};

const rgb = (channels) => `rgb(${channels[0]}, ${channels[1]}, ${channels[2]})`;

const COVERAGE_COLORS = {
  emptyBg: [248, 250, 252],
  emptyBorder: [226, 232, 240],
  emptyText: [100, 116, 139],
  redBg: [254, 226, 226],
  redBorder: [254, 202, 202],
  redText: [190, 18, 60],
  greenBg: [220, 252, 231],
  greenBorder: [187, 247, 208],
  greenText: [21, 128, 61],
  blueBg: [219, 234, 254],
  blueBorder: [147, 197, 253],
  blueText: [29, 78, 216],
  redBar: [244, 63, 94],
  greenBar: [16, 185, 129],
  blueBar: [37, 99, 235],
};

const coverageRatio = (neededValue, coveredValue) => {
  const needed = Number(neededValue || 0);
  const covered = Number(coveredValue || 0);
  if (needed <= FTE_EPSILON) return covered > FTE_EPSILON ? 1.5 : null;
  return covered / needed;
};

const coveragePalette = (ratioValue) => {
  if (ratioValue === null || !Number.isFinite(Number(ratioValue))) {
    return {
      bg: COVERAGE_COLORS.emptyBg,
      border: COVERAGE_COLORS.emptyBorder,
      text: COVERAGE_COLORS.emptyText,
      bar: COVERAGE_COLORS.emptyBorder,
    };
  }
  const ratio = Math.max(0, Number(ratioValue));
  if (ratio <= 1) {
    const amount = clamp(ratio, 0, 1);
    return {
      bg: mixColor(COVERAGE_COLORS.redBg, COVERAGE_COLORS.greenBg, amount),
      border: mixColor(COVERAGE_COLORS.redBorder, COVERAGE_COLORS.greenBorder, amount),
      text: mixColor(COVERAGE_COLORS.redText, COVERAGE_COLORS.greenText, amount),
      bar: mixColor(COVERAGE_COLORS.redBar, COVERAGE_COLORS.greenBar, amount),
    };
  }
  const overAmount = clamp((ratio - 1) / 0.55, 0, 1);
  return {
    bg: mixColor(COVERAGE_COLORS.greenBg, COVERAGE_COLORS.blueBg, overAmount),
    border: mixColor(COVERAGE_COLORS.greenBorder, COVERAGE_COLORS.blueBorder, overAmount),
    text: mixColor(COVERAGE_COLORS.greenText, COVERAGE_COLORS.blueText, overAmount),
    bar: mixColor(COVERAGE_COLORS.greenBar, COVERAGE_COLORS.blueBar, overAmount),
  };
};

const coverageCellStyle = (row) => {
  const needed = roundMathFte(row?.needed || 0);
  const covered = Number(row?.coveredRounded ?? roundMathFte(row?.covered || 0));
  const palette = coveragePalette(coverageRatio(needed, covered));
  return {
    backgroundColor: rgb(palette.bg),
    borderColor: rgb(palette.border),
    color: rgb(palette.text),
  };
};

const coverageBarStyle = (row, kind) => {
  if (kind === 'needed') {
    return { backgroundColor: Number(row?.needed || 0) > FTE_EPSILON ? 'rgb(59, 130, 246)' : rgb(COVERAGE_COLORS.emptyBorder) };
  }
  const needed = roundMathFte(row?.needed || 0);
  const covered = Number(row?.coveredRounded ?? roundMathFte(row?.covered || 0));
  return { backgroundColor: rgb(coveragePalette(coverageRatio(needed, covered)).bar) };
};

const coverageDayCardStyle = (stats = {}) => {
  const needed = Number(stats.roundedNeededFteHours ?? stats.neededFteHours ?? 0);
  const covered = Number(stats.roundedCoveredFteHours ?? stats.coveredFteHours ?? 0);
  const over = Number(stats.overFteHours || 0);
  const ratio = needed <= FTE_EPSILON
    ? (covered > FTE_EPSILON || over > FTE_EPSILON ? 1.5 : null)
    : (covered + over) / needed;
  const palette = coveragePalette(ratio);
  return {
    backgroundColor: rgb(palette.bg),
    borderColor: rgb(palette.border),
    color: rgb(palette.text),
  };
};

const coverageProgressStyle = (stats = {}) => {
  const needed = Number(stats.roundedNeededFteHours ?? stats.neededFteHours ?? 0);
  const covered = Number(stats.roundedCoveredFteHours ?? stats.coveredFteHours ?? 0);
  const over = Number(stats.overFteHours || 0);
  const ratio = needed <= FTE_EPSILON
    ? (covered > FTE_EPSILON || over > FTE_EPSILON ? 1.5 : null)
    : (covered + over) / needed;
  return { backgroundColor: rgb(coveragePalette(ratio).bar) };
};

const formatTime = (minutes) => {
  const normalized = ((Math.round(Number(minutes || 0)) % 1440) + 1440) % 1440;
  return `${String(Math.floor(normalized / 60)).padStart(2, '0')}:${String(normalized % 60).padStart(2, '0')}`;
};

const formatDurationHours = (minutes) => {
  const total = Math.max(0, Math.round(Number(minutes || 0)));
  const hours = Math.floor(total / 60);
  const rest = total % 60;
  return rest > 0 ? `${hours}ч ${String(rest).padStart(2, '0')}м` : `${hours}ч`;
};

const parseTemplateTime = (value) => {
  const raw = String(value || '').trim();
  if (!raw) return null;
  const [hourRaw, minuteRaw = '0'] = raw.includes('/') ? raw.split('/') : raw.split(':');
  const hour = Number(hourRaw);
  const minute = Number(minuteRaw || 0);
  if (!Number.isFinite(hour) || !Number.isFinite(minute) || hour < 0 || hour > 23 || minute < 0 || minute > 59) {
    return null;
  }
  return hour * 60 + minute;
};

const parseTemplateLabel = (label) => {
  const raw = String(label || '').trim();
  if (!raw.includes('*')) return null;
  const [startRaw, endRaw] = raw.split('*');
  const startMinute = parseTemplateTime(startRaw);
  const endClockMinute = parseTemplateTime(endRaw);
  if (startMinute === null || endClockMinute === null) return null;
  let endMinute = endClockMinute;
  if (endMinute <= startMinute) endMinute += 1440;
  if (endMinute - startMinute < MIN_SHIFT_MINUTES) return null;
  return {
    label: raw,
    start: formatTime(startMinute),
    end: formatTime(endMinute),
    startMinute,
    endMinute,
    durationMinutes: endMinute - startMinute,
    overnight: endMinute > 1440,
  };
};

const defaultBreakDurationsForShift = (durationMinutes) => {
  const duration = Number(durationMinutes || 0);
  if (duration >= 5 * 60 && duration < 6 * 60) return [15];
  if (duration >= 6 * 60 && duration < 8 * 60) return [15, 15];
  if (duration >= 8 * 60 && duration < 11 * 60) return [15, 30, 15];
  if (duration >= 11 * 60) return [15, 30, 15, 15];
  return [];
};

const computeDefaultBreaks = (startMinute, endMinute) => {
  const start = Number(startMinute || 0);
  const end = Number(endMinute || 0);
  const duration = end - start;
  if (duration <= 0) return [];

  const snap5 = (value) => Math.round(Number(value || 0) / 5) * 5;
  const durations = defaultBreakDurationsForShift(duration);
  const count = durations.length;
  return durations
    .map((size, index) => {
      const center = start + duration * ((index + 1) / (count + 1));
      const snappedCenter = snap5(center);
      const breakStart = clamp(snap5(snappedCenter - size / 2), start, end);
      const breakEnd = clamp(breakStart + size, start, end);
      return breakEnd > breakStart ? { start: breakStart, end: breakEnd } : null;
    })
    .filter(Boolean);
};

const normalizeShiftTiming = (shift) => {
  const rawStart = Number(shift?.startMinute || 0);
  const rawEnd = Number(shift?.endMinute || rawStart + MIN_SHIFT_MINUTES);
  const startMinute = clamp(snapMinutes(rawStart), 0, 1439);
  const endMinute = clamp(snapMinutes(rawEnd), startMinute + MIN_SHIFT_MINUTES, MAX_SHIFT_END_MINUTES);
  return {
    ...shift,
    startMinute,
    endMinute,
    start: formatTime(startMinute),
    end: formatTime(endMinute),
    durationMinutes: endMinute - startMinute,
    overnight: endMinute > 1440,
    breaks: computeDefaultBreaks(startMinute, endMinute),
  };
};

const normalizeTemplateForLocalUse = (template) => {
  const parsed = parseTemplateLabel(template?.label);
  if (!parsed) return null;
  return {
    ...template,
    ...parsed,
    id: String(template?.id || `local-${template?.rate || 1}-${parsed.startMinute}-${parsed.endMinute}-${parsed.label}`),
    rate: Number(template?.rate || 1),
    enabled: template?.enabled !== false,
  };
};

// Направление планировщика выводим из apiPrefix: чат, «Основа ОП» отдела продаж
// (IC-1, #470) или линия СЗоВ. Отдельного пропа нет намеренно — его новая витрина
// может забыть проставить, и планировщик молча сел бы на шаблоны и аукцион линии.
const plannerDirectionFor = (apiPrefix) => {
  const prefix = String(apiPrefix || '');
  if (prefix.includes('/chat')) return 'chat';
  if (prefix.includes('/resource_fte/op')) return 'op';
  return 'line';
};

// Ключ хранилища — СВОЙ на каждое направление. Наборы смен разные (в чате нет 7*16
// и 9*18, зато есть 12*21), и на общем ключе чат читал шаблоны линии, до своей ручки
// не доходил вовсе и предлагал ставку 0,5, которой в чате не существует. У линии ключ
// прежний, без суффикса: иначе её сохранённые шаблоны пропали бы у всех.
const templateStorageKey = (apiPrefix) => (
  plannerDirectionFor(apiPrefix) === 'line'
    ? TEMPLATE_STORAGE_KEY
    : `${TEMPLATE_STORAGE_KEY}_${plannerDirectionFor(apiPrefix)}`
);

// Ставки — тоже СВОИ на каждое направление: у линии есть половинная, в чате её нет
// (решение владельца 27.08.2026). Направление выводим из apiPrefix тем же приёмом, что и
// ключ хранилища выше, а не отдельным пропом: проп новая витрина может забыть проставить,
// и редактор молча вернул бы чату ставку 0,5 — шаблоны на неё генератор чата не возьмёт.
const LINE_TEMPLATE_RATES = [1, 0.75, 0.5];
const CHAT_TEMPLATE_RATES = [1, 0.75];

const templateRatesFor = (apiPrefix) => (
  plannerDirectionFor(apiPrefix) === 'chat'
    ? CHAT_TEMPLATE_RATES
    : LINE_TEMPLATE_RATES
);

// Аукцион смен идёт на нескольких направлениях, и планировщик обязан спрашивать СВОЁ:
// иначе покрытие недели чата считалось бы по взятым сменам линии, а «Основы ОП» — по
// сменам линии СЗоВ. Направление выводим из apiPrefix тем же приёмом, что ключ
// хранилища и ставки выше; коды — прогоны аукциона (db/core.py).
const auctionDirectionFor = (apiPrefix) => {
  const direction = plannerDirectionFor(apiPrefix);
  if (direction === 'chat') return 'chat';
  if (direction === 'op') return 'op_osnova';
  return 'line';
};

// Телефонные смены (постановка #304, Сабыр Азана). Чат-операторы отдельно
// закрывают телефон, поэтому такие смены ставятся руками поверх сгенерированного
// графика, В РАСЧЁТ РЕСУРСОВ НЕ ВХОДЯТ (покрытие и FTE их не видят) и на всех
// экранах красятся зелёным. Набор жёстко задан постановкой — две смены по 9 часов.
const PHONE_SHIFT_KIND = 'phone';

const PHONE_SHIFT_TEMPLATES = [
  { id: 'phone-08-17', label: '8*17', rate: 1 },
  { id: 'phone-17-02', label: '17*02', rate: 1 },
];

const isPhoneShift = (shift) => String(shift?.shiftKind || '') === PHONE_SHIFT_KIND;

// Подписи для меню кнопки «+ Линия»: «17*02» человеку ничего не говорит.
const PHONE_SHIFT_MENU_ITEMS = PHONE_SHIFT_TEMPLATES.map((template) => {
  const parsed = parseTemplateLabel(template.label);
  return {
    ...template,
    timeLabel: parsed ? `${parsed.start}–${parsed.end}` : template.label,
    durationLabel: parsed ? formatDurationHours(parsed.durationMinutes) : '',
  };
});

// Выбор вида смены нужен только чату: телефон закрывают его операторы. Направление
// выводим из apiPrefix тем же приёмом, что ключ хранилища, ставки и аукцион выше.
const phoneShiftsEnabledFor = (apiPrefix) => auctionDirectionFor(apiPrefix) === 'chat';

// Шаблоны «Основы ОП» — общие на сервере: их видят все, кому открыт её расчёт, а пока их не
// сохраняли, сервер собирает их из нынешнего графика «Основы» (владелец 30.11.2026). У линии и
// чата — по-прежнему в браузере каждого. Направление — тем же приёмом, что ключ хранилища выше.
const sharedTemplatesFor = (apiPrefix) => plannerDirectionFor(apiPrefix) === 'op';
// Правка поля «Шаблон» идёт на каждое нажатие клавиши: на сервер — после паузы.
const SHARED_TEMPLATES_SAVE_DELAY_MS = 800;

// Прироста (инцидентов) у «Основы ОП» нет — его переключатель и плитка были бы вечным «+0,0».
const incidentUpliftShownFor = (apiPrefix) => plannerDirectionFor(apiPrefix) !== 'op';

const loadStoredTemplates = (apiPrefix) => {
  if (typeof window === 'undefined') return [];
  try {
    const parsed = JSON.parse(window.localStorage.getItem(templateStorageKey(apiPrefix)) || '[]');
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
};

const storeTemplates = (templates, apiPrefix) => {
  if (typeof window === 'undefined') return;
  window.localStorage.setItem(templateStorageKey(apiPrefix), JSON.stringify(templates || []));
};

const getCoverageVisualState = (row) => {
  const needed = roundMathFte(row?.needed || 0);
  const covered = Number(row?.coveredRounded ?? roundMathFte(row?.covered || 0));
  if (covered + FTE_EPSILON < needed) return 'deficit';
  if (covered > needed + FTE_EPSILON) return 'over';
  if (needed > 0) return 'covered';
  return 'empty';
};

const isLockedPlannerShift = (shift) => Boolean(
  shift?.isLocked
  || shift?.locked
  || shift?.excludeFromAuction
  || shift?.source === 'work_schedule_carry_in'
);

const isCopyablePlannerShift = (shift) => Boolean(
  shift
  && !shift.readOnly
  && shift.source !== 'auction'
  && !isLockedPlannerShift(shift)
);

const hasUsableCoverageTarget = (day) => (
  Boolean(day)
  && Array.isArray(day.coverage)
  && day.coverage.some((row) => Number(row?.rawNeeded ?? row?.realNeeded ?? row?.needed ?? 0) > FTE_EPSILON)
);

const normalizeCoverageProjectionDay = (day, fallbackDate) => ({
  ...(day || {}),
  date: day?.date || fallbackDate,
  shifts: [],
  readOnly: true,
  isCoverageProjection: true,
  source: 'next_week_projection',
});

const clonePlannerDays = (days) =>
  (days || []).map((day) => ({
    ...day,
    coverage: (day.coverage || []).map((row) => ({ ...row })),
    shifts: (day.shifts || []).map((shift) => ({
      ...shift,
      breaks: (shift.breaks || []).map((breakItem) => ({ ...breakItem })),
    })),
    stats: day.stats ? { ...day.stats } : day.stats,
  }));

const plannerDaysSignature = (days) => JSON.stringify(
  (days || []).map((day) => ({
    date: day.date,
    shifts: (day.shifts || []).map((shift) => ({
      id: shift.id,
      templateId: shift.templateId,
      rate: shift.rate,
      label: shift.label,
      source: shift.source,
      tone: shift.tone,
      shiftKind: shift.shiftKind || '',
      startMinute: shift.startMinute,
      endMinute: shift.endMinute,
      breaks: shift.breaks || [],
    })),
  })),
);

const coverageTone = (row) => {
  const state = getCoverageVisualState(row);
  if (state === 'deficit' || state === 'over' || state === 'covered') return 'border text-slate-900';
  return 'border-slate-200 bg-slate-50 text-slate-500';
};

const coverageBarTone = (row, kind) => {
  if (kind === 'needed') {
    return Number(row?.needed || 0) > 0 ? 'bg-blue-500' : 'bg-slate-200';
  }
  const state = getCoverageVisualState(row);
  if (state === 'deficit') return 'bg-rose-500';
  if (state === 'over') return 'bg-blue-500';
  if (state === 'covered') return 'bg-emerald-500';
  return 'bg-slate-200';
};

const buildCoverageFromDays = (days) => {
  const dayCount = days.length;
  const target = Array.from({ length: dayCount * 24 }, (_, index) => {
    const dayIndex = Math.floor(index / 24);
    const hour = index % 24;
    const row = days[dayIndex]?.coverage?.[hour] || {};
    const rawNeeded = row.rawNeeded ?? row.needed ?? 0;
    return roundMathFte(rawNeeded);
  });
  const rawTarget = Array.from({ length: dayCount * 24 }, (_, index) => {
    const dayIndex = Math.floor(index / 24);
    const hour = index % 24;
    return Number(days[dayIndex]?.coverage?.[hour]?.rawNeeded || 0);
  });
  const baseRawTarget = Array.from({ length: dayCount * 24 }, (_, index) => {
    const dayIndex = Math.floor(index / 24);
    const hour = index % 24;
    const row = days[dayIndex]?.coverage?.[hour] || {};
    return Number(row.baseRawNeeded ?? row.rawNeeded ?? 0);
  });
  const upliftRawTarget = Array.from({ length: dayCount * 24 }, (_, index) => {
    const dayIndex = Math.floor(index / 24);
    const hour = index % 24;
    const row = days[dayIndex]?.coverage?.[hour] || {};
    return Number(row.incidentUpliftNeeded || 0);
  });
  const covered = Array.from({ length: dayCount * 24 }, () => 0);

  days.forEach((day, dayIndex) => {
    (day.shifts || []).forEach((shift) => {
      // Auction-mode shifts include both claimed and available lots so the
      // timeline can visualise the full auction supply; coverage stats should
      // only credit lots that are actually taken.
      if (shift && shift.source === 'auction' && shift.auctionStatus !== 'claimed') {
        return;
      }
      // Телефонная смена закрывает телефон, а не чаты: в расчёт ресурсов она не
      // входит ни здесь, ни в итогах дня и периода, которые считаются отсюда же.
      if (isPhoneShift(shift)) return;
      const startAbs = dayIndex * 1440 + Number(shift.startMinute || 0);
      const endAbs = dayIndex * 1440 + Number(shift.endMinute || 0);
      for (let hourIndex = 0; hourIndex < covered.length; hourIndex += 1) {
        const hourStart = hourIndex * 60;
        const hourEnd = hourStart + 60;
        const overlap = Math.max(0, Math.min(endAbs, hourEnd) - Math.max(startAbs, hourStart));
        if (overlap <= 0) continue;
        covered[hourIndex] += overlap / 60;
      }
    });
  });

  const nextDays = days.map((day, dayIndex) => {
    const coverage = Array.from({ length: 24 }, (_, hour) => {
      const index = dayIndex * 24 + hour;
      const needed = target[index];
      const currentCovered = Number(covered[index] || 0);
      const coveredRounded = roundMathFte(currentCovered);
      const sourceRow = days[dayIndex]?.coverage?.[hour] || {};
      return {
        hour,
        needed,
        rawNeeded: rawTarget[index],
        realNeeded: rawTarget[index],
        baseRawNeeded: baseRawTarget[index],
        baseNeeded: roundMathFte(baseRawTarget[index]),
        incidentUpliftNeeded: upliftRawTarget[index],
        incidentAdjustedNeeded: rawTarget[index],
        covered: currentCovered,
        coveredRounded,
        deficit: Math.max(0, needed - coveredRounded),
        over: Math.max(0, coveredRounded - needed),
        incidentUpliftSources: sourceRow.incidentUpliftSources || sourceRow.incident_uplift_sources || [],
      };
    });
    const stats = coverage.reduce(
      (acc, row) => {
        acc.realNeededFteHours += Number(row.rawNeeded || 0);
        acc.baseRealNeededFteHours += Number(row.baseRawNeeded ?? row.rawNeeded ?? 0);
        acc.incidentUpliftFteHours += Number(row.incidentUpliftNeeded || 0);
        acc.neededFteHours += row.needed;
        acc.roundedNeededFteHours += row.needed;
        acc.realCoveredFteHours += row.covered;
        acc.roundedCoveredFteHours += row.coveredRounded;
        acc.realCoveredNeedFteHours += Math.min(row.covered, Number(row.rawNeeded || 0));
        acc.coveredFteHours += Math.min(row.coveredRounded, row.needed);
        acc.deficitFteHours += row.deficit;
        acc.overFteHours += row.over;
        return acc;
      },
      {
        realNeededFteHours: 0,
        baseRealNeededFteHours: 0,
        incidentUpliftFteHours: 0,
        neededFteHours: 0,
        roundedNeededFteHours: 0,
        realCoveredFteHours: 0,
        roundedCoveredFteHours: 0,
        realCoveredNeedFteHours: 0,
        coveredFteHours: 0,
        deficitFteHours: 0,
        overFteHours: 0,
      },
    );
    stats.coveragePercent = stats.neededFteHours > 0 ? (stats.coveredFteHours / stats.neededFteHours) * 100 : 0;
    stats.realCoveragePercent = stats.realNeededFteHours > 0
      ? (stats.realCoveredNeedFteHours / stats.realNeededFteHours) * 100
      : 0;
    return { ...day, coverage, stats };
  });

  const summary = nextDays.reduce(
    (acc, day) => {
      acc.realNeededFteHours += Number(day.stats?.realNeededFteHours || 0);
      acc.baseRealNeededFteHours += Number(day.stats?.baseRealNeededFteHours || 0);
      acc.incidentUpliftFteHours += Number(day.stats?.incidentUpliftFteHours || 0);
      acc.neededFteHours += Number(day.stats?.neededFteHours || 0);
      acc.roundedNeededFteHours += Number(day.stats?.roundedNeededFteHours || day.stats?.neededFteHours || 0);
      acc.realCoveredFteHours += Number(day.stats?.realCoveredFteHours || 0);
      acc.roundedCoveredFteHours += Number(day.stats?.roundedCoveredFteHours || 0);
      acc.realCoveredNeedFteHours += Number(day.stats?.realCoveredNeedFteHours || 0);
      acc.coveredFteHours += Number(day.stats?.coveredFteHours || 0);
      acc.deficitFteHours += Number(day.stats?.deficitFteHours || 0);
      acc.overFteHours += Number(day.stats?.overFteHours || 0);
      return acc;
    },
    {
      realNeededFteHours: 0,
      baseRealNeededFteHours: 0,
      incidentUpliftFteHours: 0,
      neededFteHours: 0,
      roundedNeededFteHours: 0,
      realCoveredFteHours: 0,
      roundedCoveredFteHours: 0,
      realCoveredNeedFteHours: 0,
      coveredFteHours: 0,
      deficitFteHours: 0,
      overFteHours: 0,
    },
  );
  summary.coveragePercent = summary.neededFteHours > 0 ? (summary.coveredFteHours / summary.neededFteHours) * 100 : 0;
  summary.realCoveragePercent = summary.realNeededFteHours > 0
    ? (summary.realCoveredNeedFteHours / summary.realNeededFteHours) * 100
    : 0;
  return { days: nextDays, summary };
};

const getVisibleDayIndices = (visibleStartAbs, visibleEndAbs, totalDays) => {
  if (!totalDays || visibleEndAbs <= visibleStartAbs) return [];
  const startDay = clamp(Math.floor(visibleStartAbs / 1440), 0, totalDays - 1);
  const endDay = clamp(Math.floor((visibleEndAbs - 0.001) / 1440), 0, totalDays - 1);
  return Array.from({ length: endDay - startDay + 1 }, (_, index) => startDay + index);
};

const buildPlannerTimeline = (days, activeDayIndex) => {
  const allDays = days || [];
  const totalDays = Math.max(1, allDays.length);
  const totalMinutes = totalDays * 1440;
  const sourceItems = allDays.flatMap((itemDay, sourceDayIndex) =>
    (itemDay.shifts || []).map((shift, sourceShiftIndex) => {
      const start = Number(shift.startMinute || 0);
      const end = Number(shift.endMinute || start + MIN_SHIFT_MINUTES);
      const startAbs = sourceDayIndex * 1440 + start;
      const endAbs = sourceDayIndex * 1440 + end;
      const visibleStartAbs = clamp(startAbs, 0, totalMinutes);
      const visibleEndAbs = clamp(endAbs, visibleStartAbs, totalMinutes);
      return {
        shift,
        sourceDayIndex,
        startAbs,
        endAbs,
        visibleStartAbs,
        visibleEndAbs,
        visibleDayIndices: getVisibleDayIndices(visibleStartAbs, visibleEndAbs, totalDays),
        sourceShiftIndex,
      };
    }),
  );
  const selectedDayIndex = clamp(Number(activeDayIndex || 0), 0, totalDays - 1);
  const selectedItems = sourceItems
    .filter((item) => item.visibleDayIndices.includes(selectedDayIndex));
  const selectedKeys = new Set(selectedItems.map((item) => `${item.sourceDayIndex}-${item.shift.id}`));
  const remainingItems = sourceItems
    .filter((item) => !selectedKeys.has(`${item.sourceDayIndex}-${item.shift.id}`));
  const lanes = [];
  const items = [];

  [...selectedItems, ...remainingItems].forEach((item) => {
    let lane = lanes.findIndex((usedDays) => item.visibleDayIndices.every((index) => !usedDays.has(index)));
    if (lane < 0) {
      lane = lanes.length;
      lanes.push(new Set());
    }
    item.visibleDayIndices.forEach((index) => lanes[lane].add(index));
    items.push({ ...item, lane });
  });

  return {
    items: items.sort((left, right) => (
      left.sourceDayIndex - right.sourceDayIndex ||
      left.lane - right.lane ||
      left.sourceShiftIndex - right.sourceShiftIndex
    )),
    laneCount: Math.max(1, lanes.length),
  };
};

const getMostVisibleTimelineDayIndex = (viewport, totalDays) => {
  if (!viewport || !totalDays) return 0;
  const dayWidth = viewport.scrollWidth / totalDays;
  if (!Number.isFinite(dayWidth) || dayWidth <= 0) return 0;
  const visibleLeft = viewport.scrollLeft;
  const visibleRight = visibleLeft + viewport.clientWidth;
  let bestIndex = 0;
  let bestWidth = -1;

  for (let index = 0; index < totalDays; index += 1) {
    const dayLeft = index * dayWidth;
    const dayRight = dayLeft + dayWidth;
    const visibleWidth = Math.max(0, Math.min(dayRight, visibleRight) - Math.max(dayLeft, visibleLeft));
    if (visibleWidth > bestWidth) {
      bestWidth = visibleWidth;
      bestIndex = index;
    }
  }

  return bestIndex;
};

const FteSumValue = ({ rounded, real, suffix = 'FTE-ч', className = 'text-slate-950' }) => (
  <div>
    <b className={className}>Округл. {formatFte(rounded)} {suffix}</b>
    <div className="mt-0.5 text-[11px] text-slate-500">Сумма без округления {formatNumber(real, 2)} {suffix}</div>
  </div>
);

const ShiftTemplateEditor = ({
  templates,
  // Ставки направления: сам редактор направления не знает, ему их передают.
  rates = LINE_TEMPLATE_RATES,
  selectedTemplateId,
  onTemplatesChange,
  onSelectedTemplateChange,
  onReset,
}) => {
  const updateTemplate = (id, patch) => {
    onTemplatesChange(
      templates.map((template) => (template.id === id ? { ...template, ...patch } : template)),
    );
  };

  const removeTemplate = (id) => {
    const next = templates.filter((template) => template.id !== id);
    onTemplatesChange(next);
    if (selectedTemplateId === id && next[0]) onSelectedTemplateChange(next[0].id);
  };

  const addTemplate = () => {
    // Новая строка — копия ПЕРВОГО шаблона текущего направления. Раньше здесь был
    // зашит линейный «9*18», которого в чате нет: такая строка уезжала в генерацию
    // чужой сменой. Запасной ярлык нужен только пока ручка направления не ответила.
    const source = templates.find((template) => template.enabled !== false) || templates[0] || null;
    const label = String(source?.label || '9*18');
    const rate = rates.includes(Number(source?.rate)) ? Number(source.rate) : rates[0];
    const parsed = parseTemplateLabel(label);
    const item = {
      id: `local-${Date.now()}`,
      rate,
      label,
      enabled: true,
      ...parsed,
    };
    onTemplatesChange([...templates, item]);
    onSelectedTemplateChange(item.id);
  };

  const enabledTemplates = templates.filter((template) => template.enabled !== false);

  return (
    <section className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2 text-sm font-semibold text-slate-900">
          <SlidersHorizontal size={16} />
          Справочник шаблонов
        </div>
        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            onClick={addTemplate}
            className="inline-flex h-9 items-center gap-2 rounded-lg border border-slate-200 bg-white px-3 text-sm font-medium text-slate-700 transition hover:bg-slate-50"
          >
            <Plus size={15} />
            Добавить
          </button>
          <button
            type="button"
            onClick={onReset}
            className="inline-flex h-9 items-center gap-2 rounded-lg border border-slate-200 bg-white px-3 text-sm font-medium text-slate-700 transition hover:bg-slate-50"
          >
            <RotateCcw size={15} />
            Сброс
          </button>
        </div>
      </div>

      <div className="mt-4 grid gap-3 md:grid-cols-[minmax(0,1fr)_220px]">
        <div className="max-h-[340px] overflow-auto rounded-lg border border-slate-200">
          <table className="min-w-[620px] w-full divide-y divide-slate-200 text-sm">
            <thead className="bg-slate-50 text-xs uppercase tracking-wide text-slate-500">
              <tr>
                <th className="px-3 py-2 text-left">Вкл</th>
                <th className="px-3 py-2 text-left">Ставка</th>
                <th className="px-3 py-2 text-left">Шаблон</th>
                <th className="px-3 py-2 text-left">Время</th>
                <th className="px-3 py-2 text-right">Действия</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 bg-white">
              {templates.map((template) => {
                const parsed = parseTemplateLabel(template.label);
                return (
                  <tr key={template.id}>
                    <td className="px-3 py-2">
                      <input
                        type="checkbox"
                        checked={template.enabled !== false}
                        onChange={(event) => updateTemplate(template.id, { enabled: event.target.checked })}
                        className="h-4 w-4 rounded border-slate-300 text-blue-600"
                      />
                    </td>
                    <td className="px-3 py-2">
                      <select
                        value={String(template.rate || 1)}
                        onChange={(event) => updateTemplate(template.id, { rate: Number(event.target.value) })}
                        className="h-9 rounded-lg border border-slate-200 bg-white px-2 text-sm outline-none focus:border-blue-400 focus:ring-2 focus:ring-blue-100"
                      >
                        {rates.map((rate) => (
                          <option key={rate} value={String(rate)}>{rate}</option>
                        ))}
                      </select>
                    </td>
                    <td className="px-3 py-2">
                      <input
                        value={template.label || ''}
                        onChange={(event) => {
                          const nextLabel = event.target.value;
                          const nextParsed = parseTemplateLabel(nextLabel);
                          updateTemplate(template.id, {
                            label: nextLabel,
                            ...(nextParsed || {}),
                          });
                        }}
                        className={`h-9 w-full rounded-lg border px-2 text-sm outline-none focus:ring-2 ${
                          parsed ? 'border-slate-200 focus:border-blue-400 focus:ring-blue-100' : 'border-rose-200 bg-rose-50 focus:border-rose-400 focus:ring-rose-100'
                        }`}
                      />
                    </td>
                    <td className="px-3 py-2 text-slate-600">
                      {parsed ? `${parsed.start}-${parsed.end}` : 'Ошибка'}
                    </td>
                    <td className="px-3 py-2 text-right">
                      <button
                        type="button"
                        onClick={() => removeTemplate(template.id)}
                        className="inline-flex h-9 w-9 items-center justify-center rounded-lg text-slate-500 transition hover:bg-rose-50 hover:text-rose-700"
                      >
                        <Trash2 size={15} />
                      </button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>

        <div className="rounded-lg border border-slate-200 bg-slate-50 p-3">
          <div className="text-xs font-semibold uppercase tracking-wide text-slate-500">Быстрое добавление</div>
          <select
            value={selectedTemplateId || enabledTemplates[0]?.id || ''}
            onChange={(event) => onSelectedTemplateChange(event.target.value)}
            className="mt-2 h-10 w-full rounded-lg border border-slate-200 bg-white px-2 text-sm outline-none focus:border-blue-400 focus:ring-2 focus:ring-blue-100"
          >
            {enabledTemplates.map((template) => (
              <option key={template.id} value={template.id}>
                {template.rate} · {template.label}
              </option>
            ))}
          </select>
          <div
            className="mt-3 grid gap-2 text-center text-xs"
            style={{ gridTemplateColumns: `repeat(${rates.length}, minmax(0, 1fr))` }}
          >
            {rates.map((rate) => (
              <div key={rate} className="rounded-lg bg-white px-2 py-2">
                <div className="font-semibold text-slate-900">{rate}</div>
                <div className="text-slate-500">
                  {templates.filter((template) => Number(template.rate) === Number(rate) && template.enabled !== false).length}
                </div>
              </div>
            ))}
          </div>
        </div>
      </div>
    </section>
  );
};

const CoverageBars = ({ coverage = [] }) => {
  const maxValue = Math.max(
    1,
    ...coverage.flatMap((row) => [
      Number(row.needed || 0),
      Number(row.coveredRounded ?? roundMathFte(row.covered || 0)),
    ]),
  );
  const rows = [
    { key: 'needed', label: 'Нужно' },
    { key: 'covered', label: 'Покрыто' },
  ];

  return (
    <div className="mt-3 rounded-lg border border-slate-200 bg-white p-3">
      <div className="mb-3 flex flex-wrap gap-3 text-xs text-slate-600">
        <span className="inline-flex items-center gap-1.5"><span className="h-2.5 w-2.5 rounded-sm bg-blue-500" />Нужно</span>
        <span className="inline-flex items-center gap-1.5"><span className="h-2.5 w-2.5 rounded-sm bg-emerald-500" />Покрыто</span>
        <span className="inline-flex items-center gap-1.5"><span className="h-2.5 w-2.5 rounded-sm bg-rose-500" />Дефицит</span>
        <span className="inline-flex items-center gap-1.5"><span className="h-2.5 w-2.5 rounded-sm bg-blue-600" />Перепокрытие</span>
      </div>
      <div className="space-y-2">
        {rows.map((rowMeta) => (
          <div key={rowMeta.key} className="grid grid-cols-[72px_minmax(0,1fr)] items-center gap-2">
            <div className="text-xs font-semibold text-slate-600">{rowMeta.label}</div>
            <div className="grid h-8 gap-1" style={{ gridTemplateColumns: 'repeat(24, minmax(24px, 1fr))' }}>
              {coverage.map((row) => {
                const value = rowMeta.key === 'needed'
                  ? Number(row.needed || 0)
                  : Number(row.coveredRounded ?? roundMathFte(row.covered || 0));
                const heightPercent = clamp((value / maxValue) * 100, value > 0 ? 28 : 12, 100);
                return (
                  <div
                    key={`${rowMeta.key}-${row.hour}`}
                    className="flex items-end rounded-md bg-slate-100 px-0.5"
                    title={`${String(row.hour).padStart(2, '0')}:00 · нужно ${formatFte(row.needed || 0)} (база ${formatNumber(row.baseRawNeeded ?? row.rawNeeded, 2)}, прирост ${formatNumber(row.incidentUpliftNeeded, 2)}) · покрыто ${formatFte(row.coveredRounded ?? roundMathFte(row.covered || 0))} (без округления ${formatNumber(row.covered, 2)})`}
                  >
                    <div
                      className={`w-full rounded-sm ${coverageBarTone(row, rowMeta.key)}`}
                      style={{ height: `${heightPercent}%`, ...coverageBarStyle(row, rowMeta.key) }}
                    />
                  </div>
                );
              })}
            </div>
          </div>
        ))}
      </div>
      <div className="mt-2 grid gap-1 pl-[80px]" style={{ gridTemplateColumns: 'repeat(24, minmax(24px, 1fr))' }}>
        {coverage.map((row) => (
          <div key={`label-${row.hour}`} className="text-center text-[10px] font-medium text-slate-400">
            {Number(row.hour) % 2 === 0 ? String(row.hour).padStart(2, '0') : ''}
          </div>
        ))}
      </div>
    </div>
  );
};

const PlannerDayRow = ({
  day,
  days = [],
  dayIndex,
  templates,
  selectedTemplateId,
  phoneShiftsEnabled = false,
  activeDragId,
  selectedShiftKey,
  splitPreview,
  coverageView,
  onTimelineRef,
  onFocusedDayChange,
  onSelectShift,
  onShiftPointerDown,
  onDeleteShift,
  onAddShift,
}) => {
  const viewportRef = useRef(null);
  const syncedHeaderRef = useRef(null);
  const syncedCoverageRef = useRef(null);
  const addMenuRef = useRef(null);
  const [isAddMenuOpen, setIsAddMenuOpen] = useState(false);
  const focusFrameRef = useRef(0);
  const scrollSyncRef = useRef({ active: false, targetLeft: 0, startedAt: 0 });
  const allDays = days.length ? days : [day].filter(Boolean);
  const totalDays = Math.max(1, allDays.length);
  const totalMinutes = totalDays * 1440;
  const timelineContentStyle = useMemo(
    () => ({
      width: `${totalDays * 100}%`,
      minWidth: `${980 * totalDays}px`,
    }),
    [totalDays],
  );
  const syncedTimelineContentStyle = useMemo(
    () => ({
      ...timelineContentStyle,
      transform: 'translate3d(0, 0, 0)',
      willChange: 'transform',
    }),
    [timelineContentStyle],
  );

  const syncPinnedTimeline = useCallback((scrollLeft) => {
    const left = Number(scrollLeft ?? viewportRef.current?.scrollLeft ?? 0);
    const transform = `translate3d(${-left}px, 0, 0)`;
    if (syncedHeaderRef.current && syncedHeaderRef.current.style.transform !== transform) {
      syncedHeaderRef.current.style.transform = transform;
    }
    if (syncedCoverageRef.current && syncedCoverageRef.current.style.transform !== transform) {
      syncedCoverageRef.current.style.transform = transform;
    }
  }, []);

  const timeline = useMemo(() => buildPlannerTimeline(allDays, dayIndex), [allDays, dayIndex]);

  const coverageRows = useMemo(
    () => allDays.flatMap((itemDay, sourceDayIndex) =>
      (itemDay.coverage || []).map((row) => ({ ...row, sourceDayIndex })),
    ),
    [allDays],
  );
  const laneTopOffset = 18;
  const coverageStickyReserve = coverageView === 'bars' ? 116 : 64;
  const rowHeight = Math.max(76, timeline.laneCount * 34 + laneTopOffset + 10 + coverageStickyReserve);
  const hourColumnCount = Math.max(24, totalDays * 24);
  const maxCoverageValue = Math.max(
    1,
    ...coverageRows.flatMap((row) => [
      Number(row.needed || 0),
      Number(row.coveredRounded ?? roundMathFte(row.covered || 0)),
    ]),
  );

  useEffect(() => {
    const viewport = viewportRef.current;
    if (!viewport) return;
    syncPinnedTimeline(viewport.scrollLeft);
    const targetIndex = clamp(Number(dayIndex || 0), 0, totalDays - 1);
    if (getMostVisibleTimelineDayIndex(viewport, totalDays) === targetIndex) return;
    const dayWidth = viewport.scrollWidth / totalDays;
    const nextLeft = targetIndex * dayWidth;
    scrollSyncRef.current = { active: true, targetLeft: nextLeft, startedAt: Date.now() };
    viewport.scrollTo({ left: nextLeft, behavior: 'smooth' });
  }, [dayIndex, syncPinnedTimeline, totalDays]);

  const reportFocusedDay = useCallback(() => {
    if (typeof onFocusedDayChange !== 'function') return;
    const viewport = viewportRef.current;
    if (!viewport) return;
    onFocusedDayChange(getMostVisibleTimelineDayIndex(viewport, totalDays));
  }, [onFocusedDayChange, totalDays]);

  const handleTimelineScroll = useCallback(() => {
    const viewport = viewportRef.current;
    if (viewport) syncPinnedTimeline(viewport.scrollLeft);
    if (typeof onFocusedDayChange !== 'function') return;
    const sync = scrollSyncRef.current;
    if (viewport && sync.active) {
      const arrived = Math.abs(viewport.scrollLeft - sync.targetLeft) <= 2;
      const expired = Date.now() - sync.startedAt > 700;
      if (!arrived && !expired) return;
      scrollSyncRef.current = { active: false, targetLeft: 0, startedAt: 0 };
    }
    if (focusFrameRef.current) window.cancelAnimationFrame(focusFrameRef.current);
    focusFrameRef.current = window.requestAnimationFrame(() => {
      focusFrameRef.current = 0;
      reportFocusedDay();
    });
  }, [onFocusedDayChange, reportFocusedDay, syncPinnedTimeline]);

  useEffect(() => () => {
    if (focusFrameRef.current) window.cancelAnimationFrame(focusFrameRef.current);
  }, []);

  const handleMiddlePanPointerDown = useCallback((event) => {
    if (event.button !== 1) return;
    const viewport = viewportRef.current;
    if (!viewport) return;
    event.preventDefault();
    const startX = event.clientX;
    const startScrollLeft = viewport.scrollLeft;
    viewport.classList.add('cursor-grabbing');

    const onMove = (moveEvent) => {
      moveEvent.preventDefault();
      const nextLeft = startScrollLeft - (moveEvent.clientX - startX);
      viewport.scrollLeft = nextLeft;
      syncPinnedTimeline(viewport.scrollLeft);
    };
    const onUp = () => {
      viewport.classList.remove('cursor-grabbing');
      window.removeEventListener('pointermove', onMove);
      window.removeEventListener('pointerup', onUp);
    };

    window.addEventListener('pointermove', onMove);
    window.addEventListener('pointerup', onUp);
  }, [syncPinnedTimeline]);

  const splitTimelineItem = splitPreview
    ? timeline.items.find((item) => item.sourceDayIndex === Number(splitPreview.dayIndex) && item.shift.id === splitPreview.shiftId)
    : null;
  const isReadOnlyDay = Boolean(day?.readOnly || day?.isCoverageProjection);

  useEffect(() => {
    if (!isAddMenuOpen) return undefined;
    const onPointerDown = (event) => {
      if (addMenuRef.current && !addMenuRef.current.contains(event.target)) setIsAddMenuOpen(false);
    };
    const onKeyDown = (event) => {
      if (event.key === 'Escape') setIsAddMenuOpen(false);
    };
    document.addEventListener('pointerdown', onPointerDown);
    document.addEventListener('keydown', onKeyDown);
    return () => {
      document.removeEventListener('pointerdown', onPointerDown);
      document.removeEventListener('keydown', onKeyDown);
    };
  }, [isAddMenuOpen]);

  useEffect(() => {
    if (isReadOnlyDay) setIsAddMenuOpen(false);
  }, [isReadOnlyDay]);

  // Пункт «Обычная смена» ставит ровно то, что выбрано в редакторе шаблонов —
  // подпись показывает какое именно окно, иначе выбор вслепую.
  const addMenuTemplateLabel = useMemo(() => {
    const template = templates.find((item) => item.id === selectedTemplateId) || templates[0] || null;
    const parsed = template ? parseTemplateLabel(template.label) : null;
    return parsed ? `${parsed.start}–${parsed.end}` : (template?.label || '');
  }, [selectedTemplateId, templates]);

  return (
    <section
      className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm"
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="text-sm font-semibold text-slate-950">{day.short || day.label}</div>
          <div className="text-xs text-slate-500">{day.date}</div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <div className="rounded-lg bg-slate-50 px-3 py-2 text-xs text-slate-600">
            <b className="text-slate-900">
              Округл. {formatFte(day.stats?.roundedCoveredFteHours ?? day.stats?.coveredFteHours)} / {formatFte(day.stats?.roundedNeededFteHours ?? day.stats?.neededFteHours)} FTE-ч
            </b>
            <div className="mt-0.5 text-[11px] text-slate-500">
              Сумма без округления {formatNumber(day.stats?.realCoveredFteHours, 2)} / {formatNumber(day.stats?.realNeededFteHours, 2)} FTE-ч
            </div>
          </div>
          {phoneShiftsEnabled ? (
            <div ref={addMenuRef} className="relative">
              <button
                type="button"
                onClick={() => setIsAddMenuOpen((current) => !current)}
                disabled={!templates.length || isReadOnlyDay}
                aria-haspopup="menu"
                aria-expanded={isAddMenuOpen}
                className="inline-flex h-9 items-center gap-2 rounded-lg border border-slate-200 bg-white px-3 text-sm font-medium text-slate-700 transition hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50"
              >
                <Plus size={15} />
                Линия
                <ChevronDown size={14} className={`text-slate-400 transition ${isAddMenuOpen ? 'rotate-180' : ''}`} />
              </button>
              {isAddMenuOpen ? (
                <div
                  role="menu"
                  className="absolute right-0 top-full z-40 mt-1 w-64 overflow-hidden rounded-xl border border-slate-200 bg-white p-1 shadow-xl ring-1 ring-slate-200/70"
                >
                  <button
                    type="button"
                    role="menuitem"
                    onClick={() => {
                      setIsAddMenuOpen(false);
                      onAddShift(dayIndex, selectedTemplateId);
                    }}
                    className="flex w-full items-center justify-between gap-3 rounded-lg px-2.5 py-2 text-left text-sm text-slate-700 transition hover:bg-slate-50 active:scale-[0.98]"
                  >
                    <span className="font-medium">Обычная смена</span>
                    <span className="shrink-0 text-xs tabular-nums text-slate-400">{addMenuTemplateLabel}</span>
                  </button>
                  <div className="mt-1 border-t border-slate-100 px-2.5 pb-1 pt-2 text-[11px] font-semibold uppercase tracking-wide text-slate-400">
                    Телефонная смена
                  </div>
                  {PHONE_SHIFT_MENU_ITEMS.map((item) => (
                    <button
                      key={item.id}
                      type="button"
                      role="menuitem"
                      onClick={() => {
                        setIsAddMenuOpen(false);
                        onAddShift(dayIndex, item.id, { phoneTemplate: item });
                      }}
                      className="flex w-full items-center justify-between gap-3 rounded-lg px-2.5 py-2 text-left text-sm text-slate-700 transition hover:bg-slate-50 active:scale-[0.98]"
                    >
                      <span className="inline-flex min-w-0 items-center gap-2">
                        <span className="h-2.5 w-2.5 shrink-0 rounded-sm bg-emerald-500" />
                        <span className="truncate font-medium tabular-nums">{item.timeLabel}</span>
                      </span>
                      <span className="shrink-0 text-xs tabular-nums text-slate-400">{item.durationLabel}</span>
                    </button>
                  ))}
                  <div className="px-2.5 pb-1.5 pt-1 text-[11px] leading-snug text-slate-400">
                    Телефонные смены не входят в расчет ресурсов.
                  </div>
                </div>
              ) : null}
            </div>
          ) : (
            <button
              type="button"
              onClick={() => onAddShift(dayIndex, selectedTemplateId)}
              disabled={!templates.length || isReadOnlyDay}
              className="inline-flex h-9 items-center gap-2 rounded-lg border border-slate-200 bg-white px-3 text-sm font-medium text-slate-700 transition hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50"
            >
              <Plus size={15} />
              Линия
            </button>
          )}
        </div>
      </div>

      <div className="mt-4">
        <div className="relative rounded-lg border border-slate-200 bg-slate-50">
          <div className="sticky top-0 z-30 rounded-t-lg border-b border-slate-200 bg-white/95 shadow-sm backdrop-blur">
            <div className="overflow-hidden">
              <div ref={syncedHeaderRef} className="flex" style={syncedTimelineContentStyle}>
                {allDays.map((itemDay, index) => (
                  <div
                    key={`${itemDay.date || index}-header`}
                    className={`relative shrink-0 border-r border-slate-300 px-2 py-2 last:border-r-0 ${
                      Number(index) === Number(dayIndex) ? 'bg-white' : 'bg-slate-50'
                    }`}
                    style={{ width: `${100 / totalDays}%` }}
                  >
                    <div className="mb-1 truncate text-[11px] font-semibold text-slate-700">
                      {itemDay.short || itemDay.label} · {itemDay.date}
                    </div>
                    <div className="grid" style={{ gridTemplateColumns: 'repeat(24, minmax(0, 1fr))' }}>
                      {Array.from({ length: 24 }, (_, hour) => (
                        <div key={hour} className="text-center text-[10px] font-medium text-slate-500">
                          {String(hour).padStart(2, '0')}
                        </div>
                      ))}
                    </div>
                  </div>
                ))}
              </div>
            </div>
          </div>

          <div
            ref={viewportRef}
            data-resource-planner-timeline="true"
            onContextMenu={(event) => event.preventDefault()}
            onAuxClick={(event) => {
              if (event.button === 1) event.preventDefault();
            }}
            onPointerDown={handleMiddlePanPointerDown}
            onScroll={handleTimelineScroll}
            className="overflow-x-auto"
          >
            <div className="relative" style={timelineContentStyle}>
              <div className="relative overflow-hidden" style={{ height: rowHeight }}>
                <div className="absolute inset-0 flex">
                  {allDays.map((itemDay, index) => (
                    <div
                      key={itemDay.date || index}
                      ref={(node) => {
                        if (typeof onTimelineRef === 'function') onTimelineRef(index, node);
                      }}
                      data-planner-day-index={index}
                      className={`relative shrink-0 border-r border-slate-300 last:border-r-0 ${
                        Number(index) === Number(dayIndex) ? 'bg-white' : 'bg-slate-50'
                      }`}
                      style={{ width: `${100 / totalDays}%` }}
                    >
                      <div className="absolute inset-0 grid" style={{ gridTemplateColumns: 'repeat(24, minmax(0, 1fr))' }}>
                        {Array.from({ length: 24 }, (_, hour) => (
                          <div key={hour} className="border-r border-slate-200/80 last:border-r-0" />
                        ))}
                      </div>
                    </div>
                  ))}
                </div>
                {timeline.items.map((item) => {
                  const { shift, sourceDayIndex, lane, startAbs, endAbs } = item;
                  const start = Number(shift.startMinute || 0);
                  const end = Number(shift.endMinute || start + MIN_SHIFT_MINUTES);
                  const visibleStart = clamp(startAbs, 0, totalMinutes);
                  const visibleEnd = clamp(endAbs, visibleStart, totalMinutes);
                  const visibleDuration = Math.max(1, visibleEnd - visibleStart);
                  const duration = Math.max(0, end - start);
                  const left = clamp((visibleStart / totalMinutes) * 100, 0, 100);
                  const width = clamp((visibleDuration / totalMinutes) * 100, 0.25, 100 - left);
                  const carryoverBoundaryAbs = (sourceDayIndex + 1) * 1440;
                  const hasCarryover = endAbs > carryoverBoundaryAbs && carryoverBoundaryAbs < visibleEnd;
                  const carryoverLeft = hasCarryover
                    ? clamp(((carryoverBoundaryAbs - visibleStart) / visibleDuration) * 100, 0, 100)
                    : 100;
                  const isActive = activeDragId === shift.id;
                  const isAuctionShift = shift.source === 'auction';
                  const isLocked = isAuctionShift || isLockedPlannerShift(shift);
                  const isIncidentUplift = shift.isIncidentUplift || shift.source === 'incident_uplift' || shift.tone === 'emerald';
                  // Телефонная смена — сплошной зелёный: постановка #304 просит
                  // выделить её визуально, а светлый зелёный уже занят доп. сменой
                  // под прирост, и рядом они бы слились.
                  const isPhone = isPhoneShift(shift);
                  const isAuctionClaimed = isAuctionShift && shift.auctionStatus === 'claimed';
                  const isAddedAuctionShift = isAuctionShift && shift.isAdded;
                  const isSelected = selectedShiftKey === `${sourceDayIndex}-${shift.id}`;
                  const inactiveShiftClass = isAuctionShift
                    ? (isAddedAuctionShift
                        ? (isAuctionClaimed
                            ? 'z-20 cursor-default border-violet-400 bg-violet-100 text-violet-900'
                            : 'z-20 cursor-default border-violet-300 bg-violet-50 text-violet-700 border-dashed')
                        : isAuctionClaimed
                          ? 'z-20 cursor-default border-emerald-400 bg-emerald-100 text-emerald-900'
                          : isPhone
                            ? 'z-20 cursor-default border-emerald-400 bg-emerald-50 text-emerald-700 border-dashed'
                            : 'z-20 cursor-default border-blue-300 bg-blue-50 text-blue-700 border-dashed')
                    : isPhone
                    ? 'z-20 cursor-grab border-emerald-600 bg-emerald-500 text-white hover:bg-emerald-600'
                    : isLockedPlannerShift(shift)
                    ? 'z-20 cursor-default border-slate-300 bg-slate-200 text-slate-700'
                    : isIncidentUplift
                    ? 'z-20 cursor-grab border-emerald-300 bg-emerald-100 text-emerald-800 hover:bg-emerald-200'
                    : 'z-20 cursor-grab border-blue-300 bg-blue-100 text-blue-800 hover:bg-blue-200';
                  return (
                    <div
                      key={`${sourceDayIndex}-${shift.id}`}
                      className={`absolute flex h-7 items-center overflow-hidden rounded-md border px-1.5 text-xs font-semibold shadow-sm transition ${
                        isActive
                          ? 'z-30 border-slate-900 bg-slate-900 text-white'
                          : inactiveShiftClass
                      } ${isSelected ? 'ring-2 ring-slate-900/40 ring-offset-1 ring-offset-white' : ''}`}
                      style={{
                        top: laneTopOffset + lane * 34,
                        left: `${left}%`,
                        width: `${width}%`,
                      }}
                      onPointerDown={(event) => {
                        if (typeof onSelectShift === 'function') onSelectShift(sourceDayIndex, shift.id);
                        if (isLocked) return;
                        if (event.button === 1) return;
                        onShiftPointerDown(event, sourceDayIndex, shift.id, 'move');
                      }}
                      onContextMenu={(event) => event.preventDefault()}
                      title={
                        isAuctionShift
                          ? `${formatTime(start)}-${formatTime(end)} · ${formatDurationHours(duration)} · ${
                              isAuctionClaimed
                                ? `Взято: ${shift.claimedBy || '—'}`
                                : 'Свободно (никто ещё не выбрал)'
                            }${isAddedAuctionShift ? ` · добавил: ${shift.addedBy || '—'}` : ''}`
                          : `${formatTime(start)}-${formatTime(end)} · ${formatDurationHours(duration)} · ${shift.label}${isPhone ? ' · телефонная смена (в расчет ресурсов не входит)' : ''}${isIncidentUplift ? ' · доп. смена под прирост' : ''}${isLocked ? ' · реальная смена из графика работы' : ''}`
                      }
                    >
                      {hasCarryover ? (
                        <div
                          className="pointer-events-none absolute inset-y-0 right-0 border-l border-amber-300 bg-amber-100/90"
                          style={{ left: `${carryoverLeft}%` }}
                        />
                      ) : null}
                      {!isLocked ? (
                        <button
                          type="button"
                          onPointerDown={(event) => {
                            if (event.button === 1) return;
                            onShiftPointerDown(event, sourceDayIndex, shift.id, 'resize-left');
                          }}
                          className="relative z-10 mr-1 h-5 w-2 cursor-ew-resize rounded bg-white/70"
                          aria-label="resize-left"
                        />
                      ) : null}
                      {isAuctionShift
                        ? <Gavel size={13} className="relative z-10 mr-1 shrink-0" />
                        : isLocked
                          ? <LockKeyhole size={13} className="relative z-10 mr-1 shrink-0" />
                          : <GripVertical size={13} className="relative z-10 mr-1 shrink-0" />}
                      <span className="relative z-10 min-w-0 flex-1 truncate">
                        {formatTime(start)}-{formatTime(end)}
                        {isAuctionShift
                          ? <> · <span className={isAuctionClaimed ? 'font-bold' : 'italic'}>{shift.label}{isAddedAuctionShift ? ' · доп.' : ''}</span></>
                          : <> · {formatDurationHours(duration)}</>
                        }
                      </span>
                      {end > 1440 ? <span className={`relative z-10 ml-1 shrink-0 rounded bg-white/70 px-1 text-[10px] ${isPhone || isIncidentUplift ? 'text-emerald-800' : 'text-blue-800'}`}>+1</span> : null}
                      {!isLocked ? (
                        <>
                          <button
                            type="button"
                            onClick={(event) => {
                              event.stopPropagation();
                              onDeleteShift(sourceDayIndex, shift.id);
                            }}
                            onPointerDown={(event) => event.stopPropagation()}
                            className="relative z-10 ml-1 flex h-5 w-5 shrink-0 items-center justify-center rounded text-current hover:bg-white/60"
                            aria-label="delete-shift"
                          >
                            <Trash2 size={12} />
                          </button>
                          <button
                            type="button"
                            onPointerDown={(event) => {
                              if (event.button === 1) return;
                              onShiftPointerDown(event, sourceDayIndex, shift.id, 'resize-right');
                            }}
                            className="relative z-10 ml-1 h-5 w-2 cursor-ew-resize rounded bg-white/70"
                            aria-label="resize-right"
                          />
                        </>
                      ) : null}
                    </div>
                  );
                })}
                {splitTimelineItem ? (
                  <>
                    <div
                      className="pointer-events-none absolute bottom-0 top-0 z-40 border-l-2 border-slate-950"
                      style={{
                        left: `${clamp(((Number(splitPreview.minute || 0) + Number(splitPreview.dayIndex || 0) * 1440) / totalMinutes) * 100, 0, 100)}%`,
                      }}
                    />
                    {(() => {
                      const split = Number(splitPreview.minute || 0) + Number(splitPreview.dayIndex || 0) * 1440;
                      const startAbs = splitTimelineItem.startAbs;
                      const endAbs = splitTimelineItem.endAbs;
                      const top = Math.max(2, laneTopOffset + Math.max(0, splitTimelineItem.lane) * 34 - 24);
                      const leftCenter = clamp((((startAbs + split) / 2) / totalMinutes) * 100, 0, 100);
                      const rightCenter = clamp((((split + endAbs) / 2) / totalMinutes) * 100, 0, 100);
                      return (
                        <>
                          <div
                            className="pointer-events-none absolute z-50 -translate-x-1/2 rounded-md bg-slate-950 px-2 py-1 text-[11px] font-semibold text-white shadow-lg"
                            style={{ top, left: `${leftCenter}%` }}
                          >
                            {formatDurationHours(split - startAbs)}
                          </div>
                          <div
                            className="pointer-events-none absolute z-50 -translate-x-1/2 rounded-md bg-slate-950 px-2 py-1 text-[11px] font-semibold text-white shadow-lg"
                            style={{ top, left: `${rightCenter}%` }}
                          >
                            {formatDurationHours(endAbs - split)}
                          </div>
                        </>
                      );
                    })()}
                  </>
                ) : null}
              </div>
            </div>
          </div>

          <div className="sticky bottom-0 z-30 rounded-b-lg border-t border-slate-200 bg-white/95 py-3 shadow-[0_-10px_24px_rgba(15,23,42,0.08)] backdrop-blur">
            <div className="overflow-hidden">
              <div ref={syncedCoverageRef} style={syncedTimelineContentStyle}>
                {coverageView === 'bars' ? (
                  <div className="rounded-lg border border-slate-200 bg-white p-3">
                    <div className="mb-3 flex flex-wrap gap-3 text-xs text-slate-600">
                      <span className="inline-flex items-center gap-1.5"><span className="h-2.5 w-2.5 rounded-sm bg-blue-500" />Нужно</span>
                      <span className="inline-flex items-center gap-1.5"><span className="h-2.5 w-2.5 rounded-sm bg-emerald-500" />Покрыто</span>
                      <span className="inline-flex items-center gap-1.5"><span className="h-2.5 w-2.5 rounded-sm bg-rose-500" />Дефицит</span>
                      <span className="inline-flex items-center gap-1.5"><span className="h-2.5 w-2.5 rounded-sm bg-blue-600" />Перепокрытие</span>
                    </div>
                    <div className="space-y-2">
                      {[
                        ['needed', 'Нужно'],
                        ['covered', 'Покрыто'],
                      ].map(([key, label]) => (
                        <div key={key} className="grid grid-cols-[72px_minmax(0,1fr)] items-center gap-2">
                          <div className="text-xs font-semibold text-slate-600">{label}</div>
                          <div className="grid h-8 gap-1" style={{ gridTemplateColumns: `repeat(${hourColumnCount}, minmax(24px, 1fr))` }}>
                            {coverageRows.map((row) => {
                              const value = key === 'needed'
                                ? Number(row.needed || 0)
                                : Number(row.coveredRounded ?? roundMathFte(row.covered || 0));
                              const heightPercent = clamp((value / maxCoverageValue) * 100, value > 0 ? 28 : 12, 100);
                              return (
                                <div
                                  key={`${key}-${row.sourceDayIndex}-${row.hour}`}
                                  className={`flex items-end rounded-md bg-slate-100 px-0.5 ${
                                    Number(row.hour) === 0 ? 'border-l-2 border-slate-300' : ''
                                  }`}
                                  title={`${allDays[row.sourceDayIndex]?.short || ''} ${String(row.hour).padStart(2, '0')}:00 · нужно ${formatFte(row.needed || 0)} · покрыто ${formatFte(row.coveredRounded ?? roundMathFte(row.covered || 0))}`}
                                >
                                  <div
                                    className={`w-full rounded-sm ${coverageBarTone(row, key)}`}
                                    style={{ height: `${heightPercent}%`, ...coverageBarStyle(row, key) }}
                                  />
                                </div>
                              );
                            })}
                          </div>
                        </div>
                      ))}
                    </div>
                  </div>
                ) : (
                  <div className="grid" style={{ gridTemplateColumns: `repeat(${hourColumnCount}, minmax(40px, 1fr))` }}>
                    {coverageRows.map((row) => (
                      <div
                        key={`${row.sourceDayIndex}-${row.hour}`}
                        className={`px-0.5 ${Number(row.hour) === 0 ? 'border-l-2 border-l-slate-300' : ''}`}
                      >
                        <div
                          className={`rounded-md border px-1 py-1 text-center text-[10px] ${coverageTone(row)}`}
                          style={coverageCellStyle(row)}
                          title={`${allDays[row.sourceDayIndex]?.short || ''} ${String(row.hour).padStart(2, '0')}:00 · округл. ${formatFte(row.coveredRounded ?? roundMathFte(row.covered || 0))}/${formatFte(row.needed || 0)} · без округления ${formatNumber(row.covered, 2)}/${formatNumber(row.rawNeeded, 2)}`}
                        >
                          <div className="font-semibold">{formatFte(row.coveredRounded ?? roundMathFte(row.covered || 0))}</div>
                          <div>{formatFte(row.needed || 0)}</div>
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </div>
          </div>
        </div>
      </div>
    </section>
  );
};

const PlannerDayCards = ({ days, selectedDayIndex, onSelect }) => (
  <div className={`grid gap-3 md:grid-cols-2 ${days.length > 7 ? 'xl:grid-cols-8' : 'xl:grid-cols-7'}`}>
    {days.map((day, dayIndex) => {
      const active = Number(selectedDayIndex) === Number(dayIndex);
      const isProjection = Boolean(day.isCoverageProjection);
      const deficit = Number(day.stats?.deficitFteHours || 0);
      const coveragePercent = Number(day.stats?.coveragePercent || 0);
      const incidentUpliftHours = Number(day.stats?.incidentUpliftFteHours || 0);
      const incidentShiftCount = (day.shifts || []).filter((shift) => (
        shift.isIncidentUplift || shift.source === 'incident_uplift' || shift.tone === 'emerald'
      )).length;
      const phoneShiftCount = (day.shifts || []).filter(isPhoneShift).length;
      return (
        <button
          key={day.date || dayIndex}
          type="button"
          onClick={() => onSelect(dayIndex)}
          className={`rounded-xl border p-3 text-left shadow-sm transition ${
            active
              ? 'border-slate-900 ring-2 ring-slate-900/15'
              : 'border-slate-200 hover:border-slate-400 hover:shadow-md'
          }`}
          style={coverageDayCardStyle(day.stats)}
        >
          <div className="flex items-start justify-between gap-2">
            <div>
              <div className="text-sm font-semibold text-slate-950">{day.short || day.label}</div>
              <div className="text-xs text-slate-600">{day.date}</div>
            </div>
            <div className="rounded-md bg-white/70 px-2 py-1 text-xs font-semibold text-slate-700 shadow-sm">
              {isProjection ? 'расчет' : (day.shifts || []).length}
            </div>
          </div>
          {incidentUpliftHours > 0.01 || incidentShiftCount > 0 ? (
            <div className="mt-2 inline-flex items-center rounded-md bg-white/70 px-2 py-1 text-[11px] font-semibold text-emerald-800 shadow-sm">
              +{formatNumber(incidentUpliftHours, 1)} FTE-ч риска · {incidentShiftCount} доп.
            </div>
          ) : null}
          {phoneShiftCount > 0 ? (
            <div className="mt-2 inline-flex items-center gap-1.5 rounded-md bg-white/70 px-2 py-1 text-[11px] font-semibold text-emerald-800 shadow-sm">
              <span className="h-2 w-2 rounded-sm bg-emerald-500" />
              {phoneShiftCount} тел.
            </div>
          ) : null}
          <div className="mt-3 grid grid-cols-2 gap-2 text-xs">
            <div>
              <div className="text-slate-600">Нужно</div>
              <b>{formatFte(day.stats?.roundedNeededFteHours ?? day.stats?.neededFteHours)}</b>
              <div className="text-slate-600">
                без округления {formatNumber(day.stats?.realNeededFteHours, 2)}
              </div>
            </div>
            <div>
              <div className="text-slate-600">Дефицит</div>
              <b className={deficit > 0.05 ? 'text-rose-700' : 'text-slate-900'}>{formatNumber(deficit, 1)}</b>
            </div>
          </div>
          <div className="mt-3 h-2 overflow-hidden rounded-full bg-white/60">
            <div
              className="h-full rounded-full"
              style={{ width: `${clamp(coveragePercent, 0, 100)}%`, ...coverageProgressStyle(day.stats) }}
            />
          </div>
        </button>
      );
    })}
  </div>
);

const ResourceSchedulePlanner = ({
  apiRoot,
  buildHeaders,
  // Префикс ручек: линия ходит в /api/resource_fte, чат — в /api/resource_fte/chat.
  // Сам планировщик одинаков, разница только в источнике потребности.
  apiPrefix = '/api/resource_fte',
  selectedWeekStart,
  selectedPeriodEnd,
  onWeekStartChange,
  onPeriodChange,
  weekPicker,
  notify,
  onOpenShiftAuction,
  // Аукцион смен пока только у линии. У чата он будет ОТДЕЛЬНЫЙ (решение владельца
  // 28.08.2026), поэтому здешнего касаться нельзя: график чата никуда не отправляется.
  enableShiftAuction = true,
  // Телефон: класс дня в календаре периода (у линии зелёным — дни, для которых
  // хватает истории; на компьютере то же показывает WeekForecastPicker).
  phoneDayTone = null,
}) => {
  const [templates, setTemplates] = useState(() => (sharedTemplatesFor(apiPrefix) ? [] : loadStoredTemplates(apiPrefix)));
  const [selectedTemplateId, setSelectedTemplateId] = useState('');
  const [plannerDays, setPlannerDays] = useState([]);
  const [savedSchedule, setSavedSchedule] = useState(null);
  const [savedScheduleSignature, setSavedScheduleSignature] = useState('');
  const [serverSummary, setServerSummary] = useState(null);
  const [capacityInfo, setCapacityInfo] = useState(null);
  const [scheduleVariants, setScheduleVariants] = useState([]);
  const [selectedVariantKey, setSelectedVariantKey] = useState('');
  const [includeIncidentUplift, setIncludeIncidentUplift] = useState(false);
  const [previewCapacityBase, setPreviewCapacityBase] = useState(null);
  const [nextMondayCoverageDay, setNextMondayCoverageDay] = useState(null);
  const [isSavedScheduleLoading, setIsSavedScheduleLoading] = useState(false);
  const [isSavingSchedule, setIsSavingSchedule] = useState(false);
  const [isTemplatesLoading, setIsTemplatesLoading] = useState(false);
  const [isGenerating, setIsGenerating] = useState(false);
  const [errorText, setErrorText] = useState('');
  const [activeDragId, setActiveDragId] = useState('');
  const [splitPreview, setSplitPreview] = useState(null);
  const [selectedDayIndex, setSelectedDayIndex] = useState(0);
  const [selectedShift, setSelectedShift] = useState(null);
  const [coverageView, setCoverageView] = useState('cards');
  const [coverageSource, setCoverageSource] = useState('planner');
  const [auctionLots, setAuctionLots] = useState([]);
  const [auctionLoading, setAuctionLoading] = useState(false);
  const [auctionError, setAuctionError] = useState('');
  const [auctionLoadedAt, setAuctionLoadedAt] = useState(null);
  const [historyPast, setHistoryPast] = useState([]);
  const [historyFuture, setHistoryFuture] = useState([]);
  // Телефон: открытый экран (календарь периода, шаблоны, добавление смены), лист
  // действий дня и правка времени смены полями «Начало/Конец» вместо перетаскивания.
  const isMobileShell = useIsMobileShell();
  const [phoneScreen, setPhoneScreen] = useState('');
  const [phoneSheet, setPhoneSheet] = useState('');
  const [phoneShiftEdit, setPhoneShiftEdit] = useState(null);
  const [phoneTemplateId, setPhoneTemplateId] = useState('');
  const phoneShiftEditShown = useRfPhoneLastPresent(phoneShiftEdit);
  const timelineRefs = useRef(new Map());
  const plannerDaysRef = useRef(plannerDays);
  const dragStartSnapshotRef = useRef(null);
  const copiedShiftRef = useRef(null);
  const suppressContextMenuUntilRef = useRef(0);

  const emit = useCallback(
    (message, type = 'success') => {
      if (typeof notify === 'function') notify(message, type);
    },
    [notify],
  );

  const setTimelineRef = useCallback((dayIndex, node) => {
    if (node) timelineRefs.current.set(dayIndex, node);
    else timelineRefs.current.delete(dayIndex);
  }, []);

  useEffect(() => {
    plannerDaysRef.current = plannerDays;
  }, [plannerDays]);

  const applyPlannerDaysUpdate = useCallback((updater) => {
    const nextDays = updater(plannerDaysRef.current);
    plannerDaysRef.current = nextDays;
    setPlannerDays(nextDays);
  }, []);

  const pushHistorySnapshot = useCallback((snapshot) => {
    const source = clonePlannerDays(snapshot || plannerDaysRef.current);
    setHistoryPast((current) => {
      const last = current[current.length - 1];
      if (last && plannerDaysSignature(last) === plannerDaysSignature(source)) return current;
      return [...current, source].slice(-60);
    });
    setHistoryFuture([]);
  }, []);

  const undoPlannerChange = useCallback(() => {
    setHistoryPast((current) => {
      if (!current.length) return current;
      const previous = current[current.length - 1];
      setHistoryFuture((future) => [clonePlannerDays(plannerDaysRef.current), ...future].slice(0, 60));
      const previousDays = clonePlannerDays(previous);
      plannerDaysRef.current = previousDays;
      setPlannerDays(previousDays);
      setSelectedShift(null);
      return current.slice(0, -1);
    });
  }, []);

  const redoPlannerChange = useCallback(() => {
    setHistoryFuture((current) => {
      if (!current.length) return current;
      const next = current[0];
      setHistoryPast((past) => [...past, clonePlannerDays(plannerDaysRef.current)].slice(-60));
      const nextDays = clonePlannerDays(next);
      plannerDaysRef.current = nextDays;
      setPlannerDays(nextDays);
      setSelectedShift(null);
      return current.slice(1);
    });
  }, []);

  // Общий набор «Основы»: сохраняется на сервер, когда читаются все шаблоны (недописанный
  // «14*2» не уходит), последняя правка перед уходом со страницы не теряется.
  const sharedTemplatesTimerRef = useRef(null);
  const sharedTemplatesPendingRef = useRef(null);
  // Направление, чей общий набор уже загружен: дальше пустой список — правка руководителя.
  const sharedTemplatesLoadedRef = useRef('');
  const saveSharedTemplates = useCallback(async (list) => {
    if (!apiRoot || !list.every((item) => parseTemplateLabel(item?.label))) return;
    try {
      await axios.put(`${apiRoot}${apiPrefix}/shift_templates`, {
        templates: list.map((item) => ({
          id: item.id, rate: Number(item.rate || 1), label: item.label, enabled: item.enabled !== false,
        })),
      }, { headers: buildHeaders() });
    } catch (error) {
      setErrorText(error?.response?.data?.error || 'Не удалось сохранить шаблоны смен');
    }
  }, [apiRoot, apiPrefix, buildHeaders]);
  const scheduleSharedTemplatesSave = useCallback((list) => {
    sharedTemplatesPendingRef.current = list;
    if (sharedTemplatesTimerRef.current) clearTimeout(sharedTemplatesTimerRef.current);
    sharedTemplatesTimerRef.current = setTimeout(() => {
      sharedTemplatesTimerRef.current = null;
      sharedTemplatesPendingRef.current = null;
      saveSharedTemplates(list);
    }, SHARED_TEMPLATES_SAVE_DELAY_MS);
  }, [saveSharedTemplates]);
  useEffect(() => () => {
    if (!sharedTemplatesTimerRef.current) return;
    clearTimeout(sharedTemplatesTimerRef.current);
    sharedTemplatesTimerRef.current = null;
    if (sharedTemplatesPendingRef.current) saveSharedTemplates(sharedTemplatesPendingRef.current);
  }, [saveSharedTemplates]);

  const applyTemplates = useCallback((nextTemplates, { persist = true } = {}) => {
    const normalized = (nextTemplates || []).map((item, index) => {
      const parsed = normalizeTemplateForLocalUse(item);
      if (parsed) return parsed;
      return {
        ...item,
        id: String(item?.id || `draft-${Date.now()}-${index}`),
        rate: Number(item?.rate || 1),
        enabled: item?.enabled !== false,
      };
    });
    setTemplates(normalized);
    if (!sharedTemplatesFor(apiPrefix)) storeTemplates(normalized, apiPrefix);
    else if (persist) scheduleSharedTemplatesSave(normalized);
    setSelectedTemplateId((current) => (normalized.some((item) => item.id === current) ? current : normalized[0]?.id || ''));
  }, [apiPrefix, scheduleSharedTemplatesSave]);

  // Направление, чей сервер ответил ПУСТЫМ набором умолчаний. У «Основы ОП» так и
  // задумано — шаблоны вносит руководитель (решение владельца 27.11.2026), и без этой
  // метки пустой ответ заново запускал бы загрузку умолчаний по кругу. У линии и чата
  // умолчания не пустые, и для них всё как было.
  const emptyDefaultTemplatesRef = useRef('');

  const loadDefaultTemplates = useCallback(async () => {
    if (!apiRoot) return;
    setIsTemplatesLoading(true);
    setErrorText('');
    try {
      const response = await axios.get(`${apiRoot}${apiPrefix}/shift_templates`, {
        headers: buildHeaders(),
      });
      const defaults = response.data?.templates || [];
      emptyDefaultTemplatesRef.current = defaults.length ? '' : apiPrefix;
      // Загрузка — не правка: общий набор «Основы» обратно на сервер не пишется.
      applyTemplates(defaults, { persist: false });
      if (sharedTemplatesFor(apiPrefix)) sharedTemplatesLoadedRef.current = apiPrefix;
    } catch (error) {
      setErrorText(error?.response?.data?.error || 'Не удалось загрузить шаблоны смен');
    } finally {
      setIsTemplatesLoading(false);
    }
  }, [apiRoot, apiPrefix, applyTemplates, buildHeaders]);

  useEffect(() => {
    if (!templates.length) {
      if (emptyDefaultTemplatesRef.current === apiPrefix) return;
      // У «Основы» пустой набор после загрузки — руководитель снял все шаблоны. Подтянуть их
      // заново значило бы спорить с отложенным сохранением пустого набора.
      if (sharedTemplatesFor(apiPrefix) && sharedTemplatesLoadedRef.current === apiPrefix) return;
      loadDefaultTemplates();
    } else if (!selectedTemplateId) {
      setSelectedTemplateId(templates[0]?.id || '');
    }
  }, [apiPrefix, loadDefaultTemplates, selectedTemplateId, templates]);

  const normalizePreviewDays = useCallback((days) =>
    (days || []).map((day) => ({
      ...day,
      shifts: (day.shifts || []).map((shift) => ({ ...shift, breaks: shift.breaks || [] })),
    })), []);

  const nextMondayProjectionDate = useMemo(() => {
    if (!plannerDays.length) return '';
    const lastDate = plannerDays[plannerDays.length - 1]?.date
      || selectedPeriodEnd
      || (selectedWeekStart ? addIsoDays(selectedWeekStart, 6) : '');
    const parsed = parseIsoDate(lastDate);
    if (!parsed || parsed.getDay() !== 0) return '';
    return addIsoDays(lastDate, 1);
  }, [plannerDays, selectedPeriodEnd, selectedWeekStart]);

  const loadSavedSchedule = useCallback(async ({ silent = true } = {}) => {
    if (!apiRoot || !selectedWeekStart) return;
    const dateFrom = selectedWeekStart;
    const dateTo = selectedPeriodEnd || selectedWeekStart;
    if (!silent) setIsSavedScheduleLoading(true);
    try {
      const response = await axios.get(`${apiRoot}${apiPrefix}/saved_schedule`, {
        params: {
          date_from: dateFrom,
          date_to: dateTo,
        },
        headers: buildHeaders(),
      });
      const schedule = response.data?.schedule || null;
      if (schedule?.days?.length) {
        const nextDays = normalizePreviewDays(schedule.days || []);
        plannerDaysRef.current = nextDays;
        setPlannerDays(nextDays);
        setSavedSchedule(schedule);
        setSavedScheduleSignature(plannerDaysSignature(nextDays));
        setSelectedDayIndex(0);
        setSelectedShift(null);
        setHistoryPast([]);
        setHistoryFuture([]);
        setScheduleVariants([]);
        setSelectedVariantKey(schedule.selectedVariantKey || '');
        setIncludeIncidentUplift(Boolean(schedule.includeIncidentUplift));
        setServerSummary(schedule.summary || null);
        setCapacityInfo(schedule.capacity || null);
        setPreviewCapacityBase(schedule.capacity || null);
        return;
      }

      setSavedSchedule(null);
      setSavedScheduleSignature('');
      const currentDays = plannerDaysRef.current || [];
      const firstDate = currentDays[0]?.date || '';
      const lastDate = currentDays[currentDays.length - 1]?.date || '';
      if (currentDays.length && (firstDate !== dateFrom || lastDate !== dateTo)) {
        plannerDaysRef.current = [];
        setPlannerDays([]);
        setServerSummary(null);
        setCapacityInfo(null);
        setScheduleVariants([]);
        setPreviewCapacityBase(null);
        setSelectedVariantKey('');
        setSelectedDayIndex(0);
        setSelectedShift(null);
        setHistoryPast([]);
        setHistoryFuture([]);
      }
    } catch (error) {
      if (!silent) emit(error?.response?.data?.error || 'Не удалось загрузить сохраненный график', 'error');
    } finally {
      if (!silent) setIsSavedScheduleLoading(false);
    }
  }, [apiRoot, apiPrefix, buildHeaders, emit, normalizePreviewDays, selectedPeriodEnd, selectedWeekStart]);

  useEffect(() => {
    loadSavedSchedule({ silent: true });
  }, [loadSavedSchedule]);

  const applyGeneratedVariant = useCallback((variant, capacityBase = previewCapacityBase) => {
    if (!variant) return;
    const nextDays = normalizePreviewDays(variant.days || []);
    plannerDaysRef.current = nextDays;
    setPlannerDays(nextDays);
    setSavedSchedule(null);
    setSavedScheduleSignature('');
    setSelectedVariantKey(variant.key || '');
    setIncludeIncidentUplift(Boolean(variant.includesIncidentUplift));
    setSelectedDayIndex(0);
    setSelectedShift(null);
    setHistoryPast([]);
    setHistoryFuture([]);
    setServerSummary(variant.summary || null);
    setCapacityInfo({
      ...(capacityBase || {}),
      rates: variant.capacityRates || capacityBase?.rates || [],
    });
  }, [normalizePreviewDays, previewCapacityBase]);

  const selectGeneratedVariant = useCallback((variantKey) => {
    const variant = scheduleVariants.find((item) => item.key === variantKey);
    applyGeneratedVariant(variant);
  }, [applyGeneratedVariant, scheduleVariants]);

  const switchIncidentUpliftMode = useCallback((nextIncludeIncidentUplift) => {
    const activeVariant = scheduleVariants.find((item) => item.key === selectedVariantKey) || scheduleVariants[0];
    const activeBaseKey = activeVariant?.baseVariantKey || activeVariant?.key || '';
    const nextVariant = scheduleVariants.find((variant) => (
      String(variant.baseVariantKey || variant.key || '') === String(activeBaseKey)
      && Boolean(variant.includesIncidentUplift) === Boolean(nextIncludeIncidentUplift)
    ));
    if (!nextVariant) {
      if (nextIncludeIncidentUplift) emit('Для выбранного периода нет рассчитанного прироста', 'error');
      return;
    }
    applyGeneratedVariant(nextVariant);
  }, [applyGeneratedVariant, emit, scheduleVariants, selectedVariantKey]);

  const generatePreview = useCallback(async () => {
    if (!apiRoot) return;
    setIsGenerating(true);
    setErrorText('');
    try {
      const response = await axios.post(
        `${apiRoot}${apiPrefix}/schedule_preview`,
        {
          date_from: selectedWeekStart,
          date_to: selectedPeriodEnd || selectedWeekStart,
          templates,
        },
        {
          headers: buildHeaders({ 'Content-Type': 'application/json' }),
        },
      );
      const preview = response.data?.preview || {};
      const capacityBase = preview.capacity || null;
      const variants = (preview.variants?.length ? preview.variants : [{
        key: preview.selectedVariant || 'templates',
        label: 'По шаблонам',
        days: preview.days || [],
        summary: preview.summary || null,
        capacityRates: preview.capacity?.rates || [],
      }]).map((variant) => ({
        ...variant,
        days: normalizePreviewDays(variant.days || []),
      }));
      const selectedKey = preview.selectedVariant || variants[0]?.key || '';
      const selectedVariant = variants.find((variant) => variant.key === selectedKey) || variants[0];
      setScheduleVariants(variants);
      setPreviewCapacityBase(capacityBase);
      applyGeneratedVariant(selectedVariant, capacityBase);
      emit('График рассчитан', 'success');
    } catch (error) {
      const message = error?.response?.data?.error || 'Не удалось сгенерировать график';
      setErrorText(message);
      emit(message, 'error');
    } finally {
      setIsGenerating(false);
    }
  }, [apiRoot, apiPrefix, applyGeneratedVariant, buildHeaders, emit, normalizePreviewDays, selectedPeriodEnd, selectedWeekStart, templates]);

  useEffect(() => {
    if (!apiRoot || !nextMondayProjectionDate || !plannerDays.length) {
      setNextMondayCoverageDay(null);
      return undefined;
    }

    let cancelled = false;
    const loadProjection = async () => {
      try {
        const response = await axios.post(
          `${apiRoot}${apiPrefix}/schedule_preview`,
          {
            date_from: nextMondayProjectionDate,
            date_to: nextMondayProjectionDate,
            templates,
          },
          {
            headers: buildHeaders({ 'Content-Type': 'application/json' }),
          },
        );
        const preview = response.data?.preview || {};
        const variants = Array.isArray(preview.variants) ? preview.variants : [];
        const preferredVariant = includeIncidentUplift
          ? (
              variants.find((variant) => variant.includesIncidentUplift)
              || variants.find((variant) => variant.key === preview.selectedVariant)
              || variants[0]
            )
          : (
              variants.find((variant) => variant.key === preview.selectedVariant && !variant.includesIncidentUplift)
              || variants.find((variant) => !variant.includesIncidentUplift)
              || variants[0]
            );
        const projectionDay = (preferredVariant?.days || preview.days || [])[0];
        if (cancelled) return;
        if (!hasUsableCoverageTarget(projectionDay)) {
          setNextMondayCoverageDay(null);
          return;
        }
        const [normalizedDay] = normalizePreviewDays([
          normalizeCoverageProjectionDay(projectionDay, nextMondayProjectionDate),
        ]);
        setNextMondayCoverageDay(normalizedDay || null);
      } catch {
        if (!cancelled) setNextMondayCoverageDay(null);
      }
    };

    loadProjection();
    return () => {
      cancelled = true;
    };
  }, [
    apiRoot,
    apiPrefix,
    buildHeaders,
    includeIncidentUplift,
    nextMondayProjectionDate,
    normalizePreviewDays,
    plannerDays.length,
    templates,
  ]);

  const fetchAuctionLots = useCallback(async () => {
    if (!apiRoot) return;
    setAuctionLoading(true);
    setAuctionError('');
    try {
      const response = await axios.get(`${apiRoot}/api/shift_auction/test_snapshot`, {
        params: { direction: auctionDirectionFor(apiPrefix) },
        headers: typeof buildHeaders === 'function' ? buildHeaders() : {}
      });
      const snapshot = response?.data?.snapshot || {};
      // Сервер отдаёт прогон из доступных человеку и чужой молча подменяет своим: лоты
      // другого прогона здесь не показываем — покрытие «Основы ОП» иначе считалось бы по
      // сменам линии СЗоВ. Ответ без direction_mode (старый сервер) принимаем как раньше.
      const sameDirection = !snapshot.direction_mode
        || String(snapshot.direction_mode) === auctionDirectionFor(apiPrefix);
      const lots = sameDirection && Array.isArray(snapshot.lots) ? snapshot.lots : [];
      setAuctionLots(lots);
      setAuctionLoadedAt(new Date());
    } catch (error) {
      const message = error?.response?.data?.error || 'Не удалось загрузить взятые смены аукциона';
      setAuctionError(message);
      emit(message, 'error');
    } finally {
      setAuctionLoading(false);
    }
  }, [apiPrefix, apiRoot, buildHeaders, emit]);

  useEffect(() => {
    if (!enableShiftAuction) return;
    if (coverageSource !== 'auction') return;
    if (auctionLoading) return;
    if (auctionLoadedAt) return;
    fetchAuctionLots();
  }, [auctionLoadedAt, auctionLoading, coverageSource, enableShiftAuction, fetchAuctionLots]);

  const auctionShiftsByDate = useMemo(() => {
    const map = new Map();
    if (!Array.isArray(auctionLots) || !auctionLots.length) return map;
    const parseHM = (value) => {
      if (!value || typeof value !== 'string') return null;
      const [h, m] = value.split(':').map((part) => Number(part));
      if (!Number.isFinite(h) || !Number.isFinite(m)) return null;
      return h * 60 + m;
    };
    auctionLots.forEach((lot, index) => {
      if (!lot) return;
      const date = lot.shift_date;
      if (!date) return;
      const status = String(lot.status || '');
      if (status !== 'claimed' && status !== 'available') return;
      const startMinute = parseHM(lot.start_time);
      const endMinuteRaw = parseHM(lot.end_time);
      if (startMinute === null || endMinuteRaw === null) return;
      const endMinute = endMinuteRaw > startMinute ? endMinuteRaw : endMinuteRaw + 24 * 60;
      const list = map.get(date) || [];
      list.push({
        id: `auction-${lot.id || index}`,
        startMinute,
        endMinute,
        readOnly: true,
        source: 'auction',
        auctionStatus: status,
        claimedBy: lot.claimed_by_name || '',
        addedBy: lot.added_by_name || '',
        isAdded: Boolean(lot.added_by),
        // Вид смены переезжает из аукциона обратно в планировщик: телефонные
        // и здесь зелёные и так же не попадают в покрытие.
        shiftKind: String(lot.shift_kind || ''),
        label: status === 'claimed'
          ? (lot.claimed_by_name || 'Занято')
          : 'Свободно'
      });
      map.set(date, list);
    });
    return map;
  }, [auctionLots]);

  const auctionClaimedCount = useMemo(
    () => Array.from(auctionShiftsByDate.values())
      .reduce((sum, list) => sum + list.filter((s) => s.auctionStatus === 'claimed').length, 0),
    [auctionShiftsByDate]
  );

  const auctionAvailableCount = useMemo(
    () => Array.from(auctionShiftsByDate.values())
      .reduce((sum, list) => sum + list.filter((s) => s.auctionStatus === 'available').length, 0),
    [auctionShiftsByDate]
  );

  const plannerDaysWithProjection = useMemo(() => {
    if (!nextMondayCoverageDay || !plannerDays.length) return plannerDays;
    const lastDate = plannerDays[plannerDays.length - 1]?.date || '';
    if (addIsoDays(lastDate, 1) !== nextMondayCoverageDay.date) return plannerDays;
    return [...plannerDays, nextMondayCoverageDay];
  }, [nextMondayCoverageDay, plannerDays]);

  const plannerDaysForCoverage = useMemo(() => {
    if (coverageSource !== 'auction') return plannerDays;
    return plannerDays.map((day) => ({
      ...day,
      shifts: auctionShiftsByDate.get(day.date) || []
    }));
  }, [auctionShiftsByDate, coverageSource, plannerDays]);

  const displayPlannerDaysForCoverage = useMemo(() => {
    if (coverageSource !== 'auction') return plannerDaysWithProjection;
    return plannerDaysWithProjection.map((day) => ({
      ...day,
      shifts: day.isCoverageProjection ? [] : (auctionShiftsByDate.get(day.date) || [])
    }));
  }, [auctionShiftsByDate, coverageSource, plannerDaysWithProjection]);

  const computed = useMemo(
    () => buildCoverageFromDays(plannerDaysForCoverage),
    [plannerDaysForCoverage]
  );
  const displayComputed = useMemo(
    () => buildCoverageFromDays(displayPlannerDaysForCoverage),
    [displayPlannerDaysForCoverage]
  );
  const computedDays = computed.days;
  const displayDays = displayComputed.days;
  const summary = computed.summary;
  const visibleScheduleVariants = useMemo(() => {
    const filtered = scheduleVariants.filter((variant) => (
      Boolean(variant.includesIncidentUplift) === Boolean(includeIncidentUplift)
    ));
    return filtered.length ? filtered : scheduleVariants.filter((variant) => !variant.includesIncidentUplift);
  }, [includeIncidentUplift, scheduleVariants]);
  const selectedGeneratedVariant = useMemo(
    () => scheduleVariants.find((variant) => variant.key === selectedVariantKey) || null,
    [scheduleVariants, selectedVariantKey],
  );
  const selectedBaseVariantKey = selectedGeneratedVariant?.baseVariantKey || selectedGeneratedVariant?.key || '';
  const matchingIncidentUpliftVariant = useMemo(() => (
    scheduleVariants.find((variant) => (
      Boolean(variant.includesIncidentUplift)
      && String(variant.baseVariantKey || variant.key || '') === String(selectedBaseVariantKey)
    )) || null
  ), [scheduleVariants, selectedBaseVariantKey]);
  const incidentUpliftAvailable = Boolean(matchingIncidentUpliftVariant);
  const incidentUpliftShown = incidentUpliftShownFor(apiPrefix);
  const displayedIncidentUpliftFteHours = Number(
    includeIncidentUplift
      ? summary.incidentUpliftFteHours
      : matchingIncidentUpliftVariant?.summary?.incidentUpliftFteHours,
  ) || 0;
  const currentScheduleSignature = useMemo(() => plannerDaysSignature(computedDays), [computedDays]);
  const hasScheduleToSave = computedDays.length > 0;
  const hasUnsavedScheduleChanges = hasScheduleToSave && currentScheduleSignature !== savedScheduleSignature;
  const canSaveSchedule = hasUnsavedScheduleChanges && !isSavingSchedule;
  const lastScheduleDate = computedDays[computedDays.length - 1]?.date || selectedPeriodEnd || selectedWeekStart;

  const saveCurrentSchedule = useCallback(async () => {
    if (!apiRoot || !computedDays.length) return;
    setIsSavingSchedule(true);
    try {
      const response = await axios.put(
        `${apiRoot}${apiPrefix}/saved_schedule`,
        {
          id: savedSchedule?.id || null,
          date_from: selectedWeekStart || computedDays[0]?.date,
          date_to: selectedPeriodEnd || computedDays[computedDays.length - 1]?.date || selectedWeekStart,
          days: computedDays,
          summary,
          capacity: capacityInfo || {},
          templates,
          selectedVariantKey: selectedVariantKey || '',
          includeIncidentUplift,
          meta: {
            serverSummary: serverSummary || null,
            selectedVariant: selectedGeneratedVariant?.key || selectedVariantKey || '',
          },
        },
        {
          headers: buildHeaders({ 'Content-Type': 'application/json' }),
        },
      );
      const schedule = response.data?.schedule || null;
      if (schedule?.days?.length) {
        const nextDays = normalizePreviewDays(schedule.days || []);
        plannerDaysRef.current = nextDays;
        setPlannerDays(nextDays);
        setSavedScheduleSignature(plannerDaysSignature(nextDays));
      } else {
        setSavedScheduleSignature(currentScheduleSignature);
      }
      setSavedSchedule(schedule);
      emit(`График сохранен: ${Number(response.data?.auction_count || 0)} смен в недельном плане`, 'success');
    } catch (error) {
      emit(error?.response?.data?.error || 'Не удалось сохранить график', 'error');
    } finally {
      setIsSavingSchedule(false);
    }
  }, [
    apiRoot,
    apiPrefix,
    buildHeaders,
    capacityInfo,
    computedDays,
    currentScheduleSignature,
    emit,
    includeIncidentUplift,
    normalizePreviewDays,
    savedSchedule?.id,
    selectedGeneratedVariant?.key,
    selectedPeriodEnd,
    selectedVariantKey,
    selectedWeekStart,
    serverSummary,
    summary,
    templates,
  ]);

  useEffect(() => {
    if (!computedDays.length) {
      setSelectedDayIndex(0);
      setSelectedShift(null);
      return;
    }
    setSelectedDayIndex((current) => clamp(Number(current || 0), 0, computedDays.length - 1));
  }, [computedDays.length]);

  const selectedTemplate = useMemo(
    () => templates.find((template) => template.id === selectedTemplateId) || templates.find((template) => template.enabled !== false) || null,
    [selectedTemplateId, templates],
  );
  const phoneShiftsEnabled = useMemo(() => phoneShiftsEnabledFor(apiPrefix), [apiPrefix]);

  useEffect(() => {
    const onKeyDown = (event) => {
      const target = event.target;
      const targetTag = String(target?.tagName || '').toLowerCase();
      if (target?.isContentEditable || ['input', 'textarea', 'select'].includes(targetTag)) return;
      const code = String(event.code || '');
      const key = String(event.key || '').toLowerCase();
      const isZ = code === 'KeyZ' || key === 'z';
      const isY = code === 'KeyY' || key === 'y';
      const isC = code === 'KeyC' || key === 'c';
      const isV = code === 'KeyV' || key === 'v';
      const isUndo = (event.ctrlKey || event.metaKey) && isZ && !event.shiftKey;
      const isRedo = (event.ctrlKey || event.metaKey) && (isY || (isZ && event.shiftKey));
      const isCopy = (event.ctrlKey || event.metaKey) && isC && !event.shiftKey && !event.altKey;
      const isPaste = (event.ctrlKey || event.metaKey) && isV && !event.shiftKey && !event.altKey;
      if (!isUndo && !isRedo && !isCopy && !isPaste) return;

      if (isCopy) {
        const sourceDayIndex = Number(selectedShift?.dayIndex);
        const sourceShifts = plannerDaysRef.current[sourceDayIndex]?.shifts || [];
        const sourceShiftIndex = sourceShifts.findIndex((item) => String(item.id) === String(selectedShift?.shiftId));
        const shift = sourceShiftIndex >= 0 ? sourceShifts[sourceShiftIndex] : null;
        if (!isCopyablePlannerShift(shift)) return;
        event.preventDefault();
        copiedShiftRef.current = {
          shift: {
            ...shift,
            breaks: (shift.breaks || []).map((breakItem) => ({ ...breakItem })),
          },
          sourceDayIndex,
          sourceShiftId: shift.id,
          sourceShiftIndex,
        };
        emit(`Смена скопирована: ${formatTime(shift.startMinute)}-${formatTime(shift.endMinute)}`);
        return;
      }

      if (isPaste) {
        const copied = copiedShiftRef.current;
        const copiedShift = copied?.shift;
        const currentDays = plannerDaysRef.current || [];
        if (!copiedShift || !currentDays.length) return;
        event.preventDefault();
        if (Number(selectedDayIndex || 0) >= currentDays.length) {
          emit('Расчетный день следующей недели доступен только для просмотра', 'error');
          return;
        }
        const targetDayIndex = clamp(Number(selectedDayIndex || 0), 0, currentDays.length - 1);
        const pastedShift = normalizeShiftTiming({
          ...copiedShift,
          id: `copy-${Date.now()}-${Math.round(Math.random() * 10000)}`,
          readOnly: false,
          isLocked: false,
          locked: false,
          excludeFromAuction: false,
          breaks: (copiedShift.breaks || []).map((breakItem) => ({ ...breakItem })),
        });
        pushHistorySnapshot();
        applyPlannerDaysUpdate((current) =>
          current.map((day, index) => {
            if (index !== targetDayIndex) return day;
            const shifts = day.shifts || [];
            const anchorShiftId = Number(selectedShift?.dayIndex) === targetDayIndex
              ? selectedShift.shiftId
              : (Number(copied.sourceDayIndex) === targetDayIndex ? copied.sourceShiftId : null);
            const anchorIndex = shifts.findIndex((shift) => String(shift.id) === String(anchorShiftId));
            const insertIndex = anchorIndex >= 0 ? anchorIndex + 1 : shifts.length;
            const nextShifts = [...shifts];
            nextShifts.splice(insertIndex, 0, pastedShift);
            return { ...day, shifts: nextShifts };
          }),
        );
        setSelectedShift({ dayIndex: targetDayIndex, shiftId: pastedShift.id });
        emit(`Смена вставлена: ${formatTime(pastedShift.startMinute)}-${formatTime(pastedShift.endMinute)}`);
        return;
      }

      event.preventDefault();
      if (isUndo) undoPlannerChange();
      else redoPlannerChange();
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [applyPlannerDaysUpdate, emit, pushHistorySnapshot, redoPlannerChange, selectedDayIndex, selectedShift, undoPlannerChange]);

  useEffect(() => {
    const onContextMenu = (event) => {
      const target = event.target;
      const isPlannerTimeline = Boolean(target?.closest?.('[data-resource-planner-timeline]'));
      if (splitPreview || Date.now() < suppressContextMenuUntilRef.current || isPlannerTimeline) {
        event.preventDefault();
      }
    };
    document.addEventListener('contextmenu', onContextMenu, true);
    return () => document.removeEventListener('contextmenu', onContextMenu, true);
  }, [splitPreview]);

  const updateShift = useCallback((dayIndex, shiftId, updater) => {
    applyPlannerDaysUpdate((current) =>
      current.map((day, index) => {
        if (index !== dayIndex) return day;
        return {
          ...day,
          shifts: (day.shifts || []).map((shift) => {
            if (shift.id !== shiftId) return shift;
            if (isLockedPlannerShift(shift)) return shift;
            const next = updater(shift);
            return normalizeShiftTiming({ ...shift, ...next });
          }),
        };
      }),
    );
  }, [applyPlannerDaysUpdate]);

  const moveShiftToTimelinePosition = useCallback((shiftId, startAbs, durationMinutes) => {
    const totalDays = plannerDaysRef.current.length;
    if (!totalDays) return;
    const duration = Math.max(MIN_SHIFT_MINUTES, Number(durationMinutes || MIN_SHIFT_MINUTES));
    const maxStartAbs = Math.max(0, totalDays * 1440 - 1);
    const nextStartAbs = clamp(snapMinutes(startAbs), 0, maxStartAbs);
    const targetDayIndex = clamp(Math.floor(nextStartAbs / 1440), 0, totalDays - 1);
    const maxLocalStart = Math.min(1439, MAX_SHIFT_END_MINUTES - duration);
    const startMinute = clamp(nextStartAbs - targetDayIndex * 1440, 0, maxLocalStart);
    const endMinute = startMinute + duration;

    applyPlannerDaysUpdate((current) => {
      const currentDayIndex = current.findIndex((day) => (day.shifts || []).some((shift) => shift.id === shiftId));
      if (currentDayIndex < 0) return current;
      const movingShift = current[currentDayIndex]?.shifts?.find((shift) => shift.id === shiftId);
      if (!movingShift || isLockedPlannerShift(movingShift)) return current;
      const nextShift = normalizeShiftTiming({
        ...movingShift,
        startMinute,
        endMinute,
      });

      return current.map((day, index) => {
        if (index === currentDayIndex && index === targetDayIndex) {
          return {
            ...day,
            shifts: (day.shifts || []).map((shift) => (shift.id === shiftId ? nextShift : shift)),
          };
        }
        if (index === currentDayIndex) {
          return { ...day, shifts: (day.shifts || []).filter((shift) => shift.id !== shiftId) };
        }
        if (index === targetDayIndex) {
          return { ...day, shifts: [...(day.shifts || []), nextShift] };
        }
        return day;
      });
    });
  }, [applyPlannerDaysUpdate]);

  const handleShiftPointerDown = useCallback(
    (event, dayIndex, shiftId, action) => {
      event.preventDefault();
      event.stopPropagation();
      const timelineNode = timelineRefs.current.get(dayIndex);
      const sourceShift = plannerDays[dayIndex]?.shifts?.find((shift) => shift.id === shiftId);
      if (!timelineNode || !sourceShift || isLockedPlannerShift(sourceShift)) return;
      const rect = timelineNode.getBoundingClientRect();
      const width = Math.max(1, rect.width);
      const originalStart = Number(sourceShift.startMinute || 0);
      const originalEnd = Number(sourceShift.endMinute || originalStart + 60);
      const originalDuration = originalEnd - originalStart;
      const originalStartAbs = dayIndex * 1440 + originalStart;

      if (event.button === 2 && action === 'move') {
        suppressContextMenuUntilRef.current = Date.now() + 1200;
        if (originalDuration < MIN_SHIFT_MINUTES * 2) return;
        const splitAtClientX = (clientX) => {
          const rawMinute = ((clientX - rect.left) / width) * 1440;
          return clamp(
            snapMinutes(rawMinute),
            originalStart + MIN_SHIFT_MINUTES,
            originalEnd - MIN_SHIFT_MINUTES,
          );
        };
        const updatePreview = (clientX, clientY) => {
          setSplitPreview({
            dayIndex,
            shiftId,
            minute: splitAtClientX(clientX),
            x: clientX,
            y: clientY,
          });
        };
        updatePreview(event.clientX, event.clientY);

        const onSplitMove = (moveEvent) => {
          moveEvent.preventDefault();
          updatePreview(moveEvent.clientX, moveEvent.clientY);
        };
        const onSplitUp = (upEvent) => {
          upEvent.preventDefault();
          window.removeEventListener('pointermove', onSplitMove);
          window.removeEventListener('pointerup', onSplitUp);
          suppressContextMenuUntilRef.current = Date.now() + 1200;
          const splitMinute = splitAtClientX(upEvent.clientX);
          setSplitPreview(null);
          pushHistorySnapshot();
          applyPlannerDaysUpdate((current) =>
            current.map((day, index) => {
              if (index !== dayIndex) return day;
              const nextShifts = [];
              (day.shifts || []).forEach((shift) => {
                if (shift.id !== shiftId) {
                  nextShifts.push(shift);
                  return;
                }
                const leftStart = Number(shift.startMinute || 0);
                const rightEnd = Number(shift.endMinute || leftStart + MIN_SHIFT_MINUTES);
                nextShifts.push({
                  ...shift,
                  id: `${shift.id}-a-${Date.now()}`,
                  endMinute: splitMinute,
                  end: formatTime(splitMinute),
                  durationMinutes: splitMinute - leftStart,
                  overnight: splitMinute > 1440,
                  breaks: computeDefaultBreaks(leftStart, splitMinute),
                });
                nextShifts.push({
                  ...shift,
                  id: `${shift.id}-b-${Date.now()}`,
                  startMinute: splitMinute,
                  start: formatTime(splitMinute),
                  endMinute: rightEnd,
                  end: formatTime(rightEnd),
                  durationMinutes: rightEnd - splitMinute,
                  overnight: rightEnd > 1440,
                  breaks: computeDefaultBreaks(splitMinute, rightEnd),
                });
              });
              return { ...day, shifts: nextShifts };
            }),
          );
        };
        window.addEventListener('pointermove', onSplitMove);
        window.addEventListener('pointerup', onSplitUp);
        return;
      }

      if (event.button !== 0) return;
      const startSnapshot = clonePlannerDays(plannerDaysRef.current);
      dragStartSnapshotRef.current = startSnapshot;
      setActiveDragId(shiftId);

      const onMove = (moveEvent) => {
        const deltaMinutes = snapMinutes(((moveEvent.clientX - event.clientX) / width) * 1440);
        if (action === 'resize-left') {
          updateShift(dayIndex, shiftId, () => ({
            startMinute: clamp(originalStart + deltaMinutes, 0, originalEnd - MIN_SHIFT_MINUTES),
            endMinute: originalEnd,
          }));
          return;
        }
        if (action === 'resize-right') {
          updateShift(dayIndex, shiftId, () => ({
            startMinute: originalStart,
            endMinute: clamp(originalEnd + deltaMinutes, originalStart + MIN_SHIFT_MINUTES, MAX_SHIFT_END_MINUTES),
          }));
          return;
        }
        moveShiftToTimelinePosition(shiftId, originalStartAbs + deltaMinutes, originalDuration);
      };

      const onUp = (upEvent) => {
        window.removeEventListener('pointermove', onMove);
        window.removeEventListener('pointerup', onUp);
        upEvent.preventDefault();
        const changed = plannerDaysSignature(startSnapshot) !== plannerDaysSignature(plannerDaysRef.current);
        if (changed) pushHistorySnapshot(startSnapshot);
        dragStartSnapshotRef.current = null;
        setActiveDragId('');
      };

      window.addEventListener('pointermove', onMove);
      window.addEventListener('pointerup', onUp);
    },
    [applyPlannerDaysUpdate, moveShiftToTimelinePosition, plannerDays, pushHistorySnapshot, updateShift],
  );

  const handleCarryoverPointerDown = useCallback(
    (event, dayIndex, shiftId, action) => {
      event.preventDefault();
      event.stopPropagation();
      if (event.button !== 0) return;

      const sourceDayIndex = dayIndex - 1;
      const timelineNode = timelineRefs.current.get(dayIndex);
      const sourceShift = plannerDays[sourceDayIndex]?.shifts?.find((shift) => shift.id === shiftId);
      if (sourceDayIndex < 0 || !timelineNode || !sourceShift || isLockedPlannerShift(sourceShift)) return;

      const rect = timelineNode.getBoundingClientRect();
      const width = Math.max(1, rect.width);
      const originalStart = Number(sourceShift.startMinute || 0);
      const originalEnd = Number(sourceShift.endMinute || originalStart + MIN_SHIFT_MINUTES);
      const originalDuration = Math.max(MIN_SHIFT_MINUTES, originalEnd - originalStart);
      const startSnapshot = clonePlannerDays(plannerDaysRef.current);

      dragStartSnapshotRef.current = startSnapshot;
      setActiveDragId(shiftId);

      const onMove = (moveEvent) => {
        const deltaMinutes = snapMinutes(((moveEvent.clientX - event.clientX) / width) * 1440);
        if (action === 'resize-right') {
          updateShift(sourceDayIndex, shiftId, () => ({
            startMinute: originalStart,
            endMinute: clamp(originalEnd + deltaMinutes, originalStart + MIN_SHIFT_MINUTES, MAX_SHIFT_END_MINUTES),
          }));
          return;
        }

        const maxStart = Math.min(1439, MAX_SHIFT_END_MINUTES - originalDuration);
        const nextStart = clamp(originalStart + deltaMinutes, 0, maxStart);
        updateShift(sourceDayIndex, shiftId, () => ({
          startMinute: nextStart,
          endMinute: nextStart + originalDuration,
        }));
      };

      const onUp = () => {
        window.removeEventListener('pointermove', onMove);
        window.removeEventListener('pointerup', onUp);
        const changed = plannerDaysSignature(startSnapshot) !== plannerDaysSignature(plannerDaysRef.current);
        if (changed) pushHistorySnapshot(startSnapshot);
        dragStartSnapshotRef.current = null;
        setActiveDragId('');
      };

      window.addEventListener('pointermove', onMove);
      window.addEventListener('pointerup', onUp);
    },
    [plannerDays, pushHistorySnapshot, updateShift],
  );

  const deleteShift = useCallback((dayIndex, shiftId) => {
    const sourceShift = plannerDaysRef.current[dayIndex]?.shifts?.find((shift) => shift.id === shiftId);
    if (isLockedPlannerShift(sourceShift)) return;
    pushHistorySnapshot();
    applyPlannerDaysUpdate((current) =>
      current.map((day, index) => (
        index === dayIndex
          ? { ...day, shifts: (day.shifts || []).filter((shift) => shift.id !== shiftId) }
          : day
      )),
    );
    setSelectedShift((current) => (
      Number(current?.dayIndex) === Number(dayIndex) && String(current?.shiftId) === String(shiftId) ? null : current
    ));
  }, [applyPlannerDaysUpdate, pushHistorySnapshot]);

  const addShift = useCallback((dayIndex, templateId, options = {}) => {
    // Телефонная смена приходит СВОИМ шаблоном (её окна заданы постановкой и в
    // редакторе шаблонов их нет), остальное — как раньше, по выбранному шаблону.
    const phoneTemplate = options?.phoneTemplate || null;
    const template = phoneTemplate || templates.find((item) => item.id === templateId) || selectedTemplate;
    const localTemplate = normalizeTemplateForLocalUse(template);
    if (!localTemplate) return;
    pushHistorySnapshot();
    const startMinute = localTemplate.startMinute;
    const endMinute = localTemplate.endMinute;
    const shift = {
      id: `manual-${Date.now()}-${Math.round(Math.random() * 10000)}`,
      templateId: localTemplate.id,
      rate: localTemplate.rate,
      label: localTemplate.label,
      start: formatTime(startMinute),
      end: formatTime(endMinute),
      startMinute,
      endMinute,
      durationMinutes: endMinute - startMinute,
      overnight: endMinute > 1440,
      breaks: computeDefaultBreaks(startMinute, endMinute),
      ...(phoneTemplate ? { shiftKind: PHONE_SHIFT_KIND } : {}),
    };
    applyPlannerDaysUpdate((current) =>
      current.map((day, index) => (
        index === dayIndex ? { ...day, shifts: [...(day.shifts || []), shift] } : day
      )),
    );
  }, [applyPlannerDaysUpdate, pushHistorySnapshot, selectedTemplate, templates]);

  const activeDayIndex = displayDays.length ? clamp(Number(selectedDayIndex || 0), 0, displayDays.length - 1) : 0;
  const activeDay = displayDays[activeDayIndex] || computedDays[0] || null;
  const activeDayIsReadOnly = Boolean(activeDay?.readOnly || activeDay?.isCoverageProjection);
  const selectedShiftKey = selectedShift ? `${selectedShift.dayIndex}-${selectedShift.shiftId}` : '';

  const selectPlannerShift = useCallback((dayIndex, shiftId) => {
    const nextDayIndex = displayDays.length
      ? clamp(Number(dayIndex || 0), 0, displayDays.length - 1)
      : Number(dayIndex || 0);
    setSelectedDayIndex(nextDayIndex);
    setSelectedShift({ dayIndex: nextDayIndex, shiftId });
  }, [displayDays.length]);

  const handleFocusedDayChange = useCallback((dayIndex) => {
    if (!displayDays.length) return;
    const nextDayIndex = clamp(Number(dayIndex || 0), 0, displayDays.length - 1);
    setSelectedDayIndex((current) => (Number(current) === nextDayIndex ? current : nextDayIndex));
  }, [displayDays.length]);

  const sortSelectedDayShifts = useCallback(() => {
    if (activeDayIsReadOnly || activeDayIndex >= plannerDaysRef.current.length) return;
    const sourceShifts = plannerDaysRef.current[activeDayIndex]?.shifts || [];
    if (sourceShifts.length < 2) return;
    const sortedShifts = [...sourceShifts].sort((a, b) => (
      Number(a.startMinute || 0) - Number(b.startMinute || 0) ||
      Number(a.endMinute || 0) - Number(b.endMinute || 0) ||
      Number(b.rate || 0) - Number(a.rate || 0) ||
      String(a.label || '').localeCompare(String(b.label || ''), 'ru')
    ));
    const currentOrder = sourceShifts.map((shift) => shift.id).join('|');
    const sortedOrder = sortedShifts.map((shift) => shift.id).join('|');
    if (currentOrder === sortedOrder) return;
    pushHistorySnapshot();
    applyPlannerDaysUpdate((current) =>
      current.map((day, index) => (
        index === activeDayIndex
          ? { ...day, shifts: sortedShifts.map((shift) => ({ ...shift, breaks: (shift.breaks || []).map((item) => ({ ...item })) })) }
          : day
      )),
    );
  }, [activeDayIndex, activeDayIsReadOnly, applyPlannerDaysUpdate, pushHistorySnapshot]);

  const resetTemplates = useCallback(async () => {
    if (sharedTemplatesFor(apiPrefix)) {
      // «Сброс» у «Основы» — для всех: сохранённый набор снимается, шаблоны снова из графика.
      if (sharedTemplatesTimerRef.current) clearTimeout(sharedTemplatesTimerRef.current);
      sharedTemplatesTimerRef.current = null;
      sharedTemplatesPendingRef.current = null;
      try {
        await axios.delete(`${apiRoot}${apiPrefix}/shift_templates`, { headers: buildHeaders() });
      } catch (error) {
        setErrorText(error?.response?.data?.error || 'Не удалось сбросить шаблоны смен');
        return;
      }
      sharedTemplatesLoadedRef.current = '';
    } else if (typeof window !== 'undefined') {
      window.localStorage.removeItem(templateStorageKey(apiPrefix));
    }
    loadDefaultTemplates();
  }, [apiRoot, apiPrefix, buildHeaders, loadDefaultTemplates]);

  // ── Телефон ───────────────────────────────────────────────────────────────
  // На компьютере смены тянут мышью по полотну суток шириной 980 px на день, с
  // ручками по краям в 8 px и разрезом правой кнопкой. На телефоне ни мыши, ни
  // правой кнопки нет, а палец на полотне двигал бы и смену, и страницу. Поэтому
  // день здесь — список смен: нажатие открывает экран со временем начала и конца,
  // запись идёт теми же updateShift и историей правок, что и перетаскивание, а
  // покрытие по часам — сеткой суток. Полотно на телефоне не монтируется вовсе.
  if (isMobileShell) {
    const rates = templateRatesFor(apiPrefix);
    const enabledTemplates = templates.filter((template) => template.enabled !== false);
    const periodStart = selectedWeekStart || computedDays[0]?.date || '';
    const periodEnd = selectedPeriodEnd || lastScheduleDate || periodStart;
    const shiftPeriod = (deltaDays) => {
      if (!periodStart) return;
      const start = addIsoDays(periodStart, deltaDays);
      const end = addIsoDays(periodEnd || periodStart, deltaDays);
      if (typeof onPeriodChange === 'function') onPeriodChange(start, end);
      else if (typeof onWeekStartChange === 'function') onWeekStartChange(start);
    };
    const dayShifts = activeDay?.shifts || [];
    const editableDay = !activeDayIsReadOnly && activeDayIndex < plannerDays.length;
    const shiftTimeLabel = (shift) => {
      const start = Number(shift.startMinute || 0);
      const end = Number(shift.endMinute || start + MIN_SHIFT_MINUTES);
      return `${formatTime(start)}–${formatTime(end)}${end > 1440 ? ' +1' : ''}`;
    };

    const openShiftEdit = (shift) => {
      setPhoneShiftEdit({
        dayIndex: activeDayIndex,
        shiftId: shift.id,
        start: phoneMinutesToClock(shift.startMinute),
        end: phoneMinutesToClock(shift.endMinute),
        rate: shift.rate,
      });
    };
    const editShown = phoneShiftEditShown;
    const editRange = editShown ? phoneShiftEditRange(editShown.start, editShown.end) : null;
    const saveShiftEdit = () => {
      if (!phoneShiftEdit || !editRange?.valid) return;
      const current = plannerDaysRef.current[phoneShiftEdit.dayIndex]?.shifts?.find((shift) => shift.id === phoneShiftEdit.shiftId);
      if (current && !isLockedPlannerShift(current)
        && (Number(current.startMinute) !== editRange.startMinute || Number(current.endMinute) !== editRange.endMinute)) {
        pushHistorySnapshot();
        updateShift(phoneShiftEdit.dayIndex, phoneShiftEdit.shiftId, () => ({
          startMinute: editRange.startMinute,
          endMinute: editRange.endMinute,
        }));
      }
      setPhoneShiftEdit(null);
    };

    // Правка шаблонов — те же действия, что у ShiftTemplateEditor на компьютере.
    const updateTemplate = (id, patch) => applyTemplates(
      templates.map((template) => (template.id === id ? { ...template, ...patch } : template)),
    );
    const addTemplate = () => {
      const source = enabledTemplates[0] || templates[0] || null;
      const label = String(source?.label || '9*18');
      const rate = rates.includes(Number(source?.rate)) ? Number(source.rate) : rates[0];
      const item = { id: `local-${Date.now()}`, rate, label, enabled: true, ...parseTemplateLabel(label) };
      applyTemplates([...templates, item]);
      setPhoneTemplateId(item.id);
    };
    const removeTemplate = (id) => {
      applyTemplates(templates.filter((template) => template.id !== id));
      setPhoneTemplateId('');
    };
    const editedTemplate = templates.find((template) => template.id === phoneTemplateId) || null;
    const editedTemplateParsed = editedTemplate ? parseTemplateLabel(editedTemplate.label) : null;

    const summaryTiles = [
      {
        key: 'covered',
        label: 'Покрыто',
        value: `${formatFte(summary.roundedCoveredFteHours ?? summary.coveredFteHours)} FTE-ч`,
        hint: `без округления ${formatNumber(summary.realCoveredFteHours ?? summary.coveredFteHours, 2)}`,
      },
      {
        key: 'needed',
        label: 'Нужно',
        value: `${formatFte(summary.roundedNeededFteHours ?? summary.neededFteHours)} FTE-ч`,
        hint: `без округления ${formatNumber(summary.realNeededFteHours ?? summary.neededFteHours, 2)}`,
      },
      {
        key: 'uplift',
        label: includeIncidentUplift ? 'Прирост учтен' : 'Риск прироста',
        value: `+${formatNumber(displayedIncidentUpliftFteHours, 1)} FTE-ч`,
        hint: includeIncidentUplift ? `база ${formatNumber(summary.baseRealNeededFteHours, 2)} FTE-ч` : 'не в основном графике',
        tone: includeIncidentUplift ? 'emerald' : 'slate',
      },
      {
        key: 'deficit',
        label: 'Дефицит',
        value: `${formatNumber(summary.deficitFteHours, 1)} FTE-ч`,
        tone: Number(summary.deficitFteHours || 0) > 0.05 ? 'rose' : 'slate',
      },
      { key: 'coverage', label: 'Закрытие', value: `${formatNumber(summary.coveragePercent, 1)}%`, tone: 'emerald' },
    ].filter((tile) => incidentUpliftShown || tile.key !== 'uplift');

    const coverageHours = activeDay?.coverage || [];
    const auctionTotal = auctionClaimedCount + auctionAvailableCount;

    return (
      <div className="flex flex-col gap-5">
        <RfPhonePeriodStepper
          label="Период графика"
          value={formatPhoneRange(periodStart, periodEnd)}
          caption={hasScheduleToSave ? (hasUnsavedScheduleChanges ? 'Есть несохраненные изменения' : 'График сохранен') : null}
          onPrev={() => shiftPeriod(-7)}
          onNext={() => shiftPeriod(7)}
          onOpen={() => setPhoneScreen('period')}
          prevLabel="Неделя назад"
          nextLabel="Неделя вперёд"
        />

        <button
          type="button"
          onClick={generatePreview}
          disabled={isGenerating || !templates.length}
          className={computedDays.length ? RF_PHONE_BUTTON.white : RF_PHONE_BUTTON.blue}
        >
          <Wand2 size={18} aria-hidden="true" />
          {isGenerating ? 'Расчет…' : computedDays.length ? 'Сгенерировать заново' : 'Сгенерировать'}
        </button>

        {errorText ? <RfPhoneNote tone="rose">{errorText}</RfPhoneNote> : null}

        <RfPhoneGroup>
          <RfPhoneRow
            title="Шаблоны смен"
            value={`${enabledTemplates.length} из ${templates.length}`}
            onClick={() => setPhoneScreen('templates')}
            chevron
          />
          {enableShiftAuction && typeof onOpenShiftAuction === 'function' ? (
            <RfPhoneRow
              title="Аукцион смен"
              onClick={() => onOpenShiftAuction({
                dateFrom: selectedWeekStart || '',
                dateTo: selectedPeriodEnd || selectedWeekStart || '',
                direction: auctionDirectionFor(apiPrefix),
              })}
              chevron
            />
          ) : null}
        </RfPhoneGroup>

        {scheduleVariants.length && (incidentUpliftShown || visibleScheduleVariants.length > 1) ? (
          <RfPhoneGroup>
            {incidentUpliftShown ? (
            <RfPhoneToggleRow
              title="С учетом прироста"
              subtitle={`+${formatNumber(displayedIncidentUpliftFteHours, 1)} FTE-ч${incidentUpliftAvailable ? '' : ' · прироста нет'}`}
              toggle={(
                <IosToggle
                  checked={includeIncidentUplift}
                  disabled={!incidentUpliftAvailable || isGenerating}
                  onChange={switchIncidentUpliftMode}
                />
              )}
            />
            ) : null}
            {visibleScheduleVariants.length > 1 ? (
              <div className="rf-m-row px-3 py-2.5">
                <div className="overflow-x-auto" style={{ scrollbarWidth: 'none' }}>
                  <IosSegmented
                    value={selectedVariantKey}
                    onChange={selectGeneratedVariant}
                    ariaLabel="Вариант графика"
                    options={visibleScheduleVariants.map((variant) => ({ value: variant.key, label: variant.label || variant.key }))}
                  />
                </div>
              </div>
            ) : null}
          </RfPhoneGroup>
        ) : null}

        {computedDays.length ? (
          <>
            <RfPhoneTiles items={summaryTiles} />

            {serverSummary || capacityInfo?.rates?.length ? (
              <RfPhoneGroup label="Расчет">
                {serverSummary ? (
                  <RfPhoneRow
                    title="Исходный расчет"
                    subtitle={`нужно ${formatFte(serverSummary.roundedNeededFteHours ?? serverSummary.neededFteHours)} · покрыто ${formatFte(serverSummary.roundedCoveredFteHours ?? serverSummary.coveredFteHours)} · перепокрытие ${formatNumber(serverSummary.overFteHours, 1)} FTE-ч`}
                    value={`${formatNumber(serverSummary.coveragePercent, 1)}%`}
                  />
                ) : null}
                {(capacityInfo?.rates || []).map((item) => {
                  const overCapacity = Number(item.weeklyShiftsOverCapacity || 0);
                  return (
                    <RfPhoneRow
                      key={item.rate}
                      title={`Ставка ${formatFte(item.rate)}`}
                      subtitle={`${Number(item.count || 0)} чел.${overCapacity > 0 ? ` · +${overCapacity} сверх ресурса` : ''}`}
                      value={`${Number(item.weeklyShiftsUsed || 0)} / ${Number(item.weeklyShiftCapacity || 0)} смен`}
                      valueClassName={overCapacity > 0 ? 'text-rose-600' : 'text-slate-500'}
                    />
                  );
                })}
              </RfPhoneGroup>
            ) : null}

            <RfPhoneSection label="Дни">
              <RfPhoneDayStrip
                ariaLabel="Дни графика"
                onSelect={(item) => setSelectedDayIndex(item.index)}
                days={displayDays.map((day, index) => ({
                  key: day.date || String(index),
                  index,
                  top: formatPhoneWeekday(day.date) || day.short,
                  main: formatPhoneShortDate(day.date).slice(0, 2),
                  bottom: day.isCoverageProjection ? 'расчет' : `${formatNumber(day.stats?.coveragePercent, 0)}%`,
                  active: index === activeDayIndex,
                  accentClassName: '',
                  style: index === activeDayIndex ? undefined : { backgroundColor: coverageDayCardStyle(day.stats).backgroundColor },
                  ariaLabel: `${formatPhoneDayTitle(day.date)}: закрытие ${formatNumber(day.stats?.coveragePercent, 0)}%, дефицит ${formatNumber(day.stats?.deficitFteHours, 1)} FTE-ч`,
                }))}
              />
            </RfPhoneSection>

            {activeDay ? (
              <>
                <RfPhoneGroup
                  label={formatPhoneDayTitle(activeDay.date) || activeDay.short}
                  right={editableDay ? (
                    <RfPhoneGroupAction label="Действия" onClick={() => setPhoneSheet('day')} />
                  ) : null}
                  hint={activeDay.isCoverageProjection ? 'Расчетный день следующей недели — только для просмотра.' : null}
                >
                  <RfPhoneRow
                    title="Покрытие"
                    subtitle={`без округления ${formatNumber(activeDay.stats?.realCoveredFteHours, 2)} / ${formatNumber(activeDay.stats?.realNeededFteHours, 2)} FTE-ч`}
                    value={`${formatFte(activeDay.stats?.roundedCoveredFteHours ?? activeDay.stats?.coveredFteHours)} / ${formatFte(activeDay.stats?.roundedNeededFteHours ?? activeDay.stats?.neededFteHours)}`}
                    valueClassName="font-semibold text-slate-900"
                  />
                  <RfPhoneRow
                    title="Дефицит"
                    value={`${formatNumber(activeDay.stats?.deficitFteHours, 1)} FTE-ч`}
                    valueClassName={Number(activeDay.stats?.deficitFteHours || 0) > 0.05 ? 'text-rose-600' : 'text-slate-500'}
                  />
                </RfPhoneGroup>

                {enableShiftAuction ? (
                  <div className="flex flex-col gap-1.5">
                    <IosSegmented
                      value={coverageSource}
                      onChange={setCoverageSource}
                      stretch
                      size="lg"
                      ariaLabel="Источник покрытия"
                      options={[
                        { value: 'planner', label: 'Расписание' },
                        { value: 'auction', label: auctionTotal > 0 ? `Аукцион ${auctionClaimedCount}/${auctionTotal}` : 'Аукцион' },
                      ]}
                    />
                    {coverageSource === 'auction' ? (
                      <p className="px-1 text-[13px] leading-snug text-slate-500">
                        {auctionError
                          ? <span className="text-rose-600">{auctionError}</span>
                          : auctionLoading && !auctionLoadedAt
                            ? 'Загружаю смены аукциона…'
                            : auctionTotal > 0
                              ? `Покрытие учитывает ${auctionClaimedCount} взятых смен${auctionAvailableCount > 0 ? `, ещё ${auctionAvailableCount} свободно` : ''}.`
                              : 'В аукционе пока нет лотов.'}
                        {' '}
                        <button type="button" onClick={fetchAuctionLots} disabled={auctionLoading} className="font-semibold text-blue-600 disabled:opacity-50">
                          {auctionLoading ? 'Обновляю…' : 'Обновить'}
                        </button>
                      </p>
                    ) : null}
                  </div>
                ) : null}

                {coverageHours.length ? (
                  <RfPhoneSection label="Покрытие по часам" hint="В клетке — покрыто и сколько нужно, FTE">
                    <div className="grid gap-1.5" style={{ gridTemplateColumns: 'repeat(6, minmax(0, 1fr))' }}>
                      {coverageHours.map((row) => (
                        <div
                          key={row.hour}
                          className="rounded-xl border px-1 py-1.5 text-center"
                          style={coverageCellStyle(row)}
                          aria-label={`${String(row.hour).padStart(2, '0')}:00 — покрыто ${formatFte(row.coveredRounded ?? roundMathFte(row.covered || 0))} из ${formatFte(row.needed || 0)}`}
                        >
                          {/* Покрыто — крупно, «из N» — строкой ниже: дробь «25,5/20,5» в
                              клетку шестой части экрана не помещалась и рвалась посреди числа. */}
                          <div className="text-[11px] tabular-nums opacity-70">{String(row.hour).padStart(2, '0')}</div>
                          <div className="text-[15px] font-semibold leading-5 tabular-nums">
                            {formatFte(row.coveredRounded ?? roundMathFte(row.covered || 0))}
                          </div>
                          <div className="whitespace-nowrap text-[11px] leading-4 tabular-nums opacity-80">из {formatFte(row.needed || 0)}</div>
                        </div>
                      ))}
                    </div>
                  </RfPhoneSection>
                ) : null}

                <RfPhoneGroup
                  label={`Смены · ${dayShifts.length}`}
                  right={editableDay && coverageSource !== 'auction' ? (
                    <RfPhoneGroupAction label="Добавить" onClick={() => setPhoneScreen('add')} disabled={!enabledTemplates.length} />
                  ) : null}
                  hint={dayShifts.length ? null : 'Смен на этот день нет.'}
                >
                  {dayShifts.map((shift) => {
                    const isAuctionShift = shift.source === 'auction';
                    const locked = isAuctionShift || isLockedPlannerShift(shift);
                    const phone = isPhoneShift(shift);
                    const uplift = shift.isIncidentUplift || shift.source === 'incident_uplift' || shift.tone === 'emerald';
                    const duration = Math.max(0, Number(shift.endMinute || 0) - Number(shift.startMinute || 0));
                    let dotClass = 'bg-blue-500';
                    // У сгенерированной смены подпись — то же время («07:00-16:00»):
                    // повторять его под временем незачем, ставка говорит больше.
                    const labelIsTime = /^\d{1,2}:\d{2}\s*[-–]\s*\d{1,2}:\d{2}$/.test(String(shift.label || '').trim());
                    const rateNote = Number(shift.rate) > 0 ? `ставка ${formatFte(shift.rate)}` : '';
                    let note = labelIsTime ? rateNote : [shift.label, rateNote].filter(Boolean).join(' · ');
                    if (isAuctionShift) {
                      dotClass = shift.auctionStatus === 'claimed' ? (shift.isAdded ? 'bg-violet-500' : 'bg-emerald-500') : 'bg-slate-300';
                      note = `${shift.auctionStatus === 'claimed' ? shift.claimedBy || 'Занято' : 'Свободно'}${shift.isAdded ? ` · доп., ${shift.addedBy || '—'}` : ''}`;
                    } else if (phone) {
                      dotClass = 'bg-emerald-600';
                      note = 'телефонная, в расчет не входит';
                    } else if (isLockedPlannerShift(shift)) {
                      dotClass = 'bg-slate-400';
                      note = [note, 'из графика работы'].filter(Boolean).join(' · ');
                    } else if (uplift) {
                      dotClass = 'bg-emerald-400';
                      note = [note, 'под прирост'].filter(Boolean).join(' · ');
                    }
                    const canEdit = editableDay && !locked;
                    return (
                      <RfPhoneRow
                        key={shift.id}
                        leading={<span className={`h-2.5 w-2.5 shrink-0 rounded-full ${dotClass}`} aria-hidden="true" />}
                        title={shiftTimeLabel(shift)}
                        strong
                        subtitle={[formatDurationHours(duration), note].filter(Boolean).join(' · ')}
                        onClick={canEdit ? () => openShiftEdit(shift) : null}
                        chevron={canEdit}
                      />
                    );
                  })}
                </RfPhoneGroup>
              </>
            ) : null}
          </>
        ) : (
          <RfPhoneEmpty
            title="Графика на период нет"
            text="Нажмите «Сгенерировать», чтобы построить смены по прогнозу периода."
          />
        )}

        {/* Кнопка появляется, только когда есть что сохранять: «График сохранен»
            висел бы поверх смен погашенной плашкой, а то же самое уже сказано
            подписью под периодом. */}
        {hasUnsavedScheduleChanges ? (
          <div className="rf-m-savebar">
            <button type="button" onClick={saveCurrentSchedule} disabled={!canSaveSchedule} className={RF_PHONE_BUTTON.blue}>
              <Save size={18} aria-hidden="true" />
              {isSavingSchedule ? 'Сохранение…' : 'Сохранить график'}
            </button>
          </div>
        ) : null}

        <MobileActionSheet
          open={phoneSheet === 'day'}
          onClose={() => setPhoneSheet('')}
          actions={[
            { key: 'undo', label: 'Отменить правку', disabled: !historyPast.length, onClick: () => { setPhoneSheet(''); undoPlannerChange(); } },
            { key: 'redo', label: 'Вернуть правку', disabled: !historyFuture.length, onClick: () => { setPhoneSheet(''); redoPlannerChange(); } },
            { key: 'sort', label: 'Сортировать смены', disabled: dayShifts.length < 2, onClick: () => { setPhoneSheet(''); sortSelectedDayShifts(); } },
          ]}
        />

        <IosModal open={phoneScreen === 'period'} onClose={() => setPhoneScreen('')} title="Период графика" subtitle={phoneDayTone ? 'зелёный день — истории хватает' : null}>
          <RfPhoneCalendar
            startValue={periodStart}
            endValue={periodEnd}
            dayTone={phoneDayTone}
            onRangeChange={(start, end) => {
              if (typeof onPeriodChange === 'function') onPeriodChange(start, end);
              else if (typeof onWeekStartChange === 'function') onWeekStartChange(start);
              setPhoneScreen('');
            }}
          />
        </IosModal>

        <IosModal
          open={phoneScreen === 'templates' || phoneScreen === 'template'}
          onClose={() => setPhoneScreen('')}
          onBack={phoneScreen === 'template' ? () => setPhoneScreen('templates') : null}
          title={phoneScreen === 'template' ? (editedTemplate?.label || 'Шаблон') : 'Шаблоны смен'}
          subtitle={phoneScreen === 'template' ? (editedTemplateParsed ? `${editedTemplateParsed.start}–${editedTemplateParsed.end}` : 'Формат: 8*17 или 9*15/30') : `Включено ${enabledTemplates.length} из ${templates.length}`}
        >
          {phoneScreen === 'template' && editedTemplate ? (
            <div className="space-y-5">
              <RfPhoneGroup hint={editedTemplateParsed ? `${formatDurationHours(editedTemplateParsed.durationMinutes)}${editedTemplateParsed.overnight ? ', до следующего дня' : ''}` : <span className="text-rose-600">Не разобрать время: пишите начало*конец, например 8*17 или 9*15/30</span>}>
                <label className="rf-m-row flex w-full items-center gap-3 px-4 py-2">
                  <span className="min-w-0 flex-1 text-[16px] text-slate-900">Шаблон</span>
                  <input
                    value={editedTemplate.label || ''}
                    onChange={(event) => {
                      const nextLabel = event.target.value;
                      updateTemplate(editedTemplate.id, { label: nextLabel, ...(parseTemplateLabel(nextLabel) || {}) });
                    }}
                    className={`rf-m-input h-9 shrink-0 rounded-lg px-3 text-right text-[16px] font-semibold tabular-nums outline-none focus:ring-2 focus:ring-blue-500/60 ${editedTemplateParsed ? 'bg-slate-100 text-slate-900' : 'bg-rose-50 text-rose-700'}`}
                  />
                </label>
                <RfPhoneSelectRow
                  label="Ставка"
                  value={String(editedTemplate.rate || 1)}
                  options={rates.map((rate) => [String(rate), String(rate)])}
                  onChange={(value) => updateTemplate(editedTemplate.id, { rate: Number(value) })}
                />
                <RfPhoneToggleRow
                  title="Используется"
                  toggle={<IosToggle checked={editedTemplate.enabled !== false} onChange={(checked) => updateTemplate(editedTemplate.id, { enabled: checked })} />}
                />
              </RfPhoneGroup>
              <RfPhoneGroup>
                <RfPhoneRow
                  title={<span className="text-rose-600">Удалить шаблон</span>}
                  onClick={() => {
                    removeTemplate(editedTemplate.id);
                    setPhoneScreen('templates');
                  }}
                />
              </RfPhoneGroup>
            </div>
          ) : (
            <div className="space-y-5">
              {rates.map((rate) => {
                const rateTemplates = templates.filter((template) => Number(template.rate) === Number(rate));
                if (!rateTemplates.length) return null;
                return (
                  <RfPhoneGroup key={rate} label={`Ставка ${rate}`}>
                    {rateTemplates.map((template) => {
                      const parsed = parseTemplateLabel(template.label);
                      return (
                        <RfPhoneRow
                          key={template.id}
                          title={template.label || '—'}
                          subtitle={parsed ? `${parsed.start}–${parsed.end} · ${formatDurationHours(parsed.durationMinutes)}` : 'Ошибка в шаблоне'}
                          muted={template.enabled === false}
                          onClick={() => {
                            setPhoneTemplateId(template.id);
                            setPhoneScreen('template');
                          }}
                          value={template.enabled === false ? 'выкл.' : null}
                          chevron
                        />
                      );
                    })}
                  </RfPhoneGroup>
                );
              })}
              <RfPhoneGroup>
                <RfPhoneRow
                  title={<span className="text-blue-600">Добавить шаблон</span>}
                  onClick={() => {
                    addTemplate();
                    setPhoneScreen('template');
                  }}
                />
                <RfPhoneRow
                  title={<span className="text-blue-600">{isTemplatesLoading ? 'Загружаю…' : 'Загрузить шаблоны направления'}</span>}
                  onClick={loadDefaultTemplates}
                  disabled={isTemplatesLoading}
                />
                <RfPhoneRow title={<span className="text-rose-600">Сбросить к стандартным</span>} onClick={resetTemplates} />
              </RfPhoneGroup>
            </div>
          )}
        </IosModal>

        <IosModal
          open={phoneScreen === 'add'}
          onClose={() => setPhoneScreen('')}
          title="Добавить смену"
          subtitle={activeDay ? formatPhoneDayTitle(activeDay.date) : ''}
        >
          <div className="space-y-5">
            {rates.map((rate) => {
              const rateTemplates = enabledTemplates.filter((template) => Number(template.rate) === Number(rate));
              if (!rateTemplates.length) return null;
              return (
                <RfPhoneGroup key={rate} label={`Ставка ${rate}`}>
                  {rateTemplates.map((template) => {
                    const parsed = parseTemplateLabel(template.label);
                    return (
                      <RfPhoneRow
                        key={template.id}
                        title={parsed ? `${parsed.start}–${parsed.end}` : template.label}
                        subtitle={`${template.label}${parsed ? ` · ${formatDurationHours(parsed.durationMinutes)}` : ''}`}
                        onClick={() => {
                          addShift(activeDayIndex, template.id);
                          setPhoneScreen('');
                        }}
                      />
                    );
                  })}
                </RfPhoneGroup>
              );
            })}
            {phoneShiftsEnabled ? (
              <RfPhoneGroup label="Телефонная смена" hint="Телефонные смены не входят в расчет ресурсов.">
                {PHONE_SHIFT_MENU_ITEMS.map((item) => (
                  <RfPhoneRow
                    key={item.id}
                    leading={<span className="h-2.5 w-2.5 shrink-0 rounded-full bg-emerald-600" aria-hidden="true" />}
                    title={item.timeLabel}
                    subtitle={item.durationLabel}
                    onClick={() => {
                      addShift(activeDayIndex, item.id, { phoneTemplate: item });
                      setPhoneScreen('');
                    }}
                  />
                ))}
              </RfPhoneGroup>
            ) : null}
          </div>
        </IosModal>

        <IosModal
          open={Boolean(phoneShiftEdit)}
          onClose={() => setPhoneShiftEdit(null)}
          title="Смена"
          subtitle={editShown && plannerDays[editShown.dayIndex]
            ? [formatPhoneDayTitle(plannerDays[editShown.dayIndex].date), Number(editShown.rate) > 0 ? `ставка ${formatFte(editShown.rate)}` : ''].filter(Boolean).join(' · ')
            : ''}
          footer={(
            <button type="button" onClick={saveShiftEdit} disabled={!editRange?.valid} className={RF_PHONE_BUTTON.blue}>
              Готово
            </button>
          )}
        >
          {editShown ? (
            <div className="space-y-5">
              <RfPhoneGroup
                hint={editRange?.valid
                  ? `${formatDurationHours(editRange.endMinute - editRange.startMinute)}${editRange.overnight ? ', до следующего дня' : ''}. Время округляется до 30 минут, перерывы расставятся заново.`
                  : <span className="text-rose-600">{editRange?.error}</span>}
              >
                {[['start', 'Начало'], ['end', 'Конец']].map(([key, label]) => (
                  <label key={key} className="rf-m-row flex w-full items-center gap-3 px-4 py-2">
                    <span className="min-w-0 flex-1 text-[16px] text-slate-900">{label}</span>
                    <input
                      type="time"
                      step={1800}
                      value={editShown[key]}
                      onChange={(event) => setPhoneShiftEdit((current) => (current ? { ...current, [key]: event.target.value } : current))}
                      className="rf-m-input h-9 shrink-0 rounded-lg bg-slate-100 px-3 text-center text-[16px] font-semibold tabular-nums text-slate-900 outline-none focus:ring-2 focus:ring-blue-500/60"
                    />
                  </label>
                ))}
              </RfPhoneGroup>
              <RfPhoneGroup>
                <RfPhoneRow
                  title={<span className="text-rose-600">Удалить смену</span>}
                  onClick={() => {
                    if (phoneShiftEdit) deleteShift(phoneShiftEdit.dayIndex, phoneShiftEdit.shiftId);
                    setPhoneShiftEdit(null);
                  }}
                />
              </RfPhoneGroup>
            </div>
          ) : null}
        </IosModal>
      </div>
    );
  }

  return (
    <div className={`space-y-4 ${hasScheduleToSave ? 'pb-24' : ''}`}>
      <section className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
        <div className="grid gap-3 xl:grid-cols-[minmax(0,1fr)_300px_auto] xl:items-start">
          <div>
            <h2 className="text-lg font-semibold text-slate-950">Генератор графиков по FTE</h2>
          </div>
          <div className="min-w-0">
            {weekPicker || (
              <div className="grid gap-2 sm:grid-cols-2">
                <input
                  type="date"
                  value={selectedWeekStart || ''}
                  onChange={(event) => {
                    if (typeof onPeriodChange === 'function') onPeriodChange(event.target.value, selectedPeriodEnd || event.target.value);
                    else if (typeof onWeekStartChange === 'function') onWeekStartChange(event.target.value);
                  }}
                  className="h-10 w-full rounded-lg border-2 border-blue-300 bg-white px-3 text-sm text-slate-900 outline-none transition focus:border-blue-400 focus:ring-2 focus:ring-blue-100"
                />
                <input
                  type="date"
                  value={selectedPeriodEnd || selectedWeekStart || ''}
                  onChange={(event) => {
                    if (typeof onPeriodChange === 'function') onPeriodChange(selectedWeekStart || event.target.value, event.target.value);
                  }}
                  className="h-10 w-full rounded-lg border-2 border-blue-300 bg-white px-3 text-sm text-slate-900 outline-none transition focus:border-blue-400 focus:ring-2 focus:ring-blue-100"
                />
              </div>
            )}
          </div>
          <div className="flex flex-wrap gap-2 xl:justify-end">
            {enableShiftAuction && typeof onOpenShiftAuction === 'function' ? (
              <button
                type="button"
                onClick={() => onOpenShiftAuction({
                  dateFrom: selectedWeekStart || '',
                  dateTo: selectedPeriodEnd || selectedWeekStart || '',
                  // Раздел открывается сразу на СВОЁМ направлении: из чата — на
                  // чатовом аукционе, а не на линии с прошлого визита.
                  direction: auctionDirectionFor(apiPrefix)
                })}
                className="inline-flex h-10 items-center gap-2 rounded-lg border border-blue-200 bg-blue-50 px-3 text-sm font-semibold text-blue-700 transition hover:bg-blue-100"
              >
                <Gavel size={16} />
                Аукцион смен
              </button>
            ) : null}
            <button
              type="button"
              onClick={loadDefaultTemplates}
              disabled={isTemplatesLoading}
              className="inline-flex h-10 items-center gap-2 rounded-lg border border-slate-200 bg-white px-3 text-sm font-medium text-slate-700 transition hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-60"
            >
              <RefreshCw size={16} className={isTemplatesLoading ? 'animate-spin' : ''} />
              Шаблоны
            </button>
            <button
              type="button"
              onClick={generatePreview}
              disabled={isGenerating || !templates.length}
              className="inline-flex h-10 items-center gap-2 rounded-lg bg-slate-900 px-4 text-sm font-semibold text-white transition hover:bg-slate-800 disabled:cursor-not-allowed disabled:bg-slate-400"
            >
              <Wand2 size={16} />
              {isGenerating ? 'Расчет...' : 'Сгенерировать'}
            </button>
          </div>
        </div>

        {errorText ? (
          <div className="mt-3 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-sm text-rose-700">
            {errorText}
          </div>
        ) : null}

        {scheduleVariants.length && (incidentUpliftShown || visibleScheduleVariants.length > 1) ? (
          <div className="mt-3 flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
            {incidentUpliftShown ? (
            <label className={`inline-flex max-w-max items-center gap-3 rounded-lg border px-3 py-2 text-sm font-semibold transition ${
              includeIncidentUplift
                ? 'border-emerald-200 bg-emerald-50 text-emerald-800'
                : 'border-slate-200 bg-slate-50 text-slate-700'
            } ${!incidentUpliftAvailable || isGenerating ? 'cursor-not-allowed opacity-60' : 'cursor-pointer'}`}>
              <input
                type="checkbox"
                checked={includeIncidentUplift}
                disabled={!incidentUpliftAvailable || isGenerating}
                onChange={(event) => switchIncidentUpliftMode(event.target.checked)}
                className="sr-only"
              />
              <span className={`relative h-5 w-9 rounded-full transition ${includeIncidentUplift ? 'bg-emerald-600' : 'bg-slate-300'}`}>
                <span className={`absolute top-0.5 h-4 w-4 rounded-full bg-white shadow transition ${includeIncidentUplift ? 'left-4' : 'left-0.5'}`} />
              </span>
              <span>Сгенерировать с учетом прироста</span>
              <span className={includeIncidentUplift ? 'text-emerald-700' : 'text-slate-500'}>
                +{formatNumber(displayedIncidentUpliftFteHours, 1)} FTE-ч
              </span>
            </label>
            ) : null}

            {visibleScheduleVariants.length > 1 ? (
              <div className="inline-flex flex-wrap rounded-lg border border-slate-200 bg-slate-50 p-1">
                {visibleScheduleVariants.map((variant) => {
                  const active = variant.key === selectedVariantKey;
                  return (
                    <button
                      key={variant.key}
                      type="button"
                      onClick={() => selectGeneratedVariant(variant.key)}
                      className={`h-8 rounded-md px-3 text-xs font-semibold transition ${
                        active
                          ? 'bg-white text-slate-950 shadow-sm'
                          : 'text-slate-600 hover:bg-white/70 hover:text-slate-900'
                      }`}
                    >
                      {variant.label || variant.key}
                    </button>
                  );
                })}
              </div>
            ) : null}
          </div>
        ) : null}

        <div className={`mt-4 grid gap-3 md:grid-cols-2 ${incidentUpliftShown ? 'xl:grid-cols-5' : 'xl:grid-cols-4'}`}>
          <div className="rounded-lg bg-slate-50 px-3 py-2">
            <div className="text-xs text-slate-500">Покрыто</div>
            <FteSumValue
              rounded={summary.roundedCoveredFteHours ?? summary.coveredFteHours}
              real={summary.realCoveredFteHours ?? summary.coveredFteHours}
            />
          </div>
          <div className="rounded-lg bg-slate-50 px-3 py-2">
            <div className="text-xs text-slate-500">Нужно</div>
            <FteSumValue
              rounded={summary.roundedNeededFteHours ?? summary.neededFteHours}
              real={summary.realNeededFteHours ?? summary.neededFteHours}
            />
          </div>
          {incidentUpliftShown ? (
          <div className={`rounded-lg px-3 py-2 ${includeIncidentUplift ? 'bg-emerald-50' : 'bg-slate-50'}`}>
            <div className={`text-xs ${includeIncidentUplift ? 'text-emerald-700' : 'text-slate-500'}`}>
              {includeIncidentUplift ? 'Прирост учтен' : 'Риск прироста'}
            </div>
            <b className={includeIncidentUplift ? 'text-emerald-700' : 'text-slate-700'}>
              +{formatNumber(displayedIncidentUpliftFteHours, 1)} FTE-ч
            </b>
            <div className={`mt-0.5 text-[11px] ${includeIncidentUplift ? 'text-emerald-700' : 'text-slate-500'}`}>
              {includeIncidentUplift
                ? `база ${formatNumber(summary.baseRealNeededFteHours, 2)} FTE-ч`
                : 'не включен в основной график'}
            </div>
          </div>
          ) : null}
          <div className="rounded-lg bg-slate-50 px-3 py-2">
            <div className="text-xs text-slate-500">Дефицит</div>
            <b className="text-rose-700">{formatNumber(summary.deficitFteHours, 1)} FTE-ч</b>
          </div>
          <div className="rounded-lg bg-slate-50 px-3 py-2">
            <div className="text-xs text-slate-500">Закрытие</div>
            <b className="text-emerald-700">{formatNumber(summary.coveragePercent, 1)}%</b>
          </div>
        </div>

        {serverSummary ? (
          <div className="mt-3 text-xs text-slate-500">
            Исходный расчет: {formatNumber(serverSummary.coveragePercent, 1)}% · нужно округл. {formatFte(serverSummary.roundedNeededFteHours ?? serverSummary.neededFteHours)} / сумма без округления {formatNumber(serverSummary.realNeededFteHours ?? serverSummary.neededFteHours, 2)} FTE-ч · покрыто округл. {formatFte(serverSummary.roundedCoveredFteHours ?? serverSummary.coveredFteHours)} / сумма без округления {formatNumber(serverSummary.realCoveredFteHours ?? serverSummary.coveredFteHours, 2)} FTE-ч · перепокрытие {formatNumber(serverSummary.overFteHours, 1)} FTE-ч
          </div>
        ) : null}
        {capacityInfo?.rates?.length ? (
          <div className="mt-2 text-xs text-slate-500">
            Ресурс ставок: {(capacityInfo.rates || []).map((item) => {
              const overCapacity = Number(item.weeklyShiftsOverCapacity || 0);
              return `${formatFte(item.rate)}: ${Number(item.weeklyShiftsUsed || 0)}/${Number(item.weeklyShiftCapacity || 0)} смен (${Number(item.count || 0)} чел.${overCapacity > 0 ? `, +${overCapacity} сверх ресурса` : ''})`;
            }).join(' · ')} · период {Number(capacityInfo.periodDayCount || computedDays.length || 0)} дн., до {Number(capacityInfo.workDaysPerOperatorPeriod || capacityInfo.workDaysPerOperatorWeek || 0)} смен на сотрудника
          </div>
        ) : null}
      </section>

      <ShiftTemplateEditor
        templates={templates}
        rates={templateRatesFor(apiPrefix)}
        selectedTemplateId={selectedTemplateId}
        onTemplatesChange={applyTemplates}
        onSelectedTemplateChange={setSelectedTemplateId}
        onReset={resetTemplates}
      />

      <div className="space-y-4">
        {computedDays.length ? (
          <>
            <PlannerDayCards
              days={displayDays}
              selectedDayIndex={activeDayIndex}
              onSelect={setSelectedDayIndex}
            />
            <div className="flex flex-col gap-3 rounded-xl border border-slate-200 bg-white p-3 shadow-sm md:flex-row md:items-center md:justify-between">
              <div>
                <div className="text-sm font-semibold text-slate-950">
                  {activeDay?.short || activeDay?.label || 'День'} · {activeDay?.date || ''}
                </div>
                <div className="text-xs text-slate-500">
                  {coverageSource === 'auction'
                    ? (
                        auctionError
                          ? <span className="text-rose-600">{auctionError}</span>
                          : auctionLoading && !auctionLoadedAt
                            ? 'Загружаю смены аукциона…'
                            : (auctionClaimedCount + auctionAvailableCount) > 0
                              ? <>
                                  Покрытие учитывает <b>{auctionClaimedCount}</b> взятых смен
                                  {auctionAvailableCount > 0 ? <> · <span className="text-blue-700">{auctionAvailableCount} ещё свободно</span> (показаны пунктиром)</> : null}
                                </>
                              : 'В аукционе пока нет лотов'
                      )
                    : 'Действия применяются к выбранному полотну'
                  }
                </div>
              </div>
              <div className="flex flex-wrap gap-2">
                <div className="inline-flex h-10 overflow-hidden rounded-lg border border-slate-200 bg-white p-1" title="Источник данных для покрытия FTE">
                  {[
                    ['planner', 'Расписание'],
                    ...(enableShiftAuction ? [['auction', 'Аукцион']] : []),
                  ].map(([key, label]) => (
                    <button
                      key={key}
                      type="button"
                      onClick={() => setCoverageSource(key)}
                      className={`inline-flex items-center gap-1.5 rounded-md px-3 text-sm font-semibold transition ${
                        coverageSource === key
                          ? 'bg-blue-600 text-white'
                          : 'text-slate-600 hover:bg-slate-50 hover:text-slate-900'
                      }`}
                    >
                      {key === 'auction' ? <Gavel size={14} /> : null}
                      <span>{label}</span>
                      {key === 'auction' && (auctionClaimedCount + auctionAvailableCount) > 0 ? (
                        <span className={`rounded px-1 text-[10px] font-bold tabular-nums ${
                          coverageSource === key ? 'bg-blue-500 text-white' : 'bg-slate-100 text-slate-600'
                        }`}>{auctionClaimedCount}/{auctionClaimedCount + auctionAvailableCount}</span>
                      ) : null}
                    </button>
                  ))}
                </div>
                {coverageSource === 'auction' ? (
                  <button
                    type="button"
                    onClick={fetchAuctionLots}
                    disabled={auctionLoading}
                    className="inline-flex h-10 items-center gap-2 rounded-lg border border-slate-200 bg-white px-3 text-sm font-medium text-slate-700 transition hover:bg-slate-50 disabled:cursor-wait disabled:opacity-60"
                    title="Обновить данные аукциона"
                  >
                    <RefreshCw size={16} className={auctionLoading ? 'animate-spin' : ''} />
                    {auctionLoading ? 'Обновляю…' : 'Обновить'}
                  </button>
                ) : null}
                <div className="inline-flex h-10 overflow-hidden rounded-lg border border-slate-200 bg-white p-1">
                  {[
                    ['cards', 'Карточки'],
                    ['bars', 'Полосы'],
                  ].map(([key, label]) => (
                    <button
                      key={key}
                      type="button"
                      onClick={() => setCoverageView(key)}
                      className={`rounded-md px-3 text-sm font-semibold transition ${
                        coverageView === key
                          ? 'bg-slate-900 text-white'
                          : 'text-slate-600 hover:bg-slate-50 hover:text-slate-900'
                      }`}
                    >
                      {label}
                    </button>
                  ))}
                </div>
                <button
                  type="button"
                  onClick={undoPlannerChange}
                  disabled={!historyPast.length}
                  className="inline-flex h-10 items-center gap-2 rounded-lg border border-slate-200 bg-white px-3 text-sm font-medium text-slate-700 transition hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-40"
                  title="Ctrl+Z"
                >
                  <Undo2 size={16} />
                  Отменить
                </button>
                <button
                  type="button"
                  onClick={redoPlannerChange}
                  disabled={!historyFuture.length}
                  className="inline-flex h-10 items-center gap-2 rounded-lg border border-slate-200 bg-white px-3 text-sm font-medium text-slate-700 transition hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-40"
                  title="Ctrl+Y"
                >
                  <Redo2 size={16} />
                  Вернуть
                </button>
                <button
                  type="button"
                  onClick={sortSelectedDayShifts}
                  disabled={activeDayIsReadOnly || (computedDays[activeDayIndex]?.shifts || []).length < 2}
                  className="inline-flex h-10 items-center gap-2 rounded-lg bg-slate-900 px-3 text-sm font-semibold text-white transition hover:bg-slate-800 disabled:cursor-not-allowed disabled:bg-slate-400"
                >
                  <ArrowDownUp size={16} />
                  Сортировать
                </button>
              </div>
            </div>
            <PlannerDayRow
              key={(displayDays || []).map((item) => item.date).join('-')}
              day={activeDay}
              days={displayDays}
              dayIndex={activeDayIndex}
              templates={templates.filter((template) => template.enabled !== false)}
              selectedTemplateId={selectedTemplateId}
              phoneShiftsEnabled={phoneShiftsEnabled}
              activeDragId={activeDragId}
              selectedShiftKey={selectedShiftKey}
              splitPreview={splitPreview}
              coverageView={coverageView}
              onTimelineRef={setTimelineRef}
              onFocusedDayChange={handleFocusedDayChange}
              onSelectShift={selectPlannerShift}
              onShiftPointerDown={handleShiftPointerDown}
              onDeleteShift={deleteShift}
              onAddShift={addShift}
            />
          </>
        ) : (
          <div className="rounded-xl border border-dashed border-slate-300 bg-white px-6 py-12 text-center text-sm text-slate-500">
            Нажмите «Сгенерировать», чтобы построить виртуальные линии смен по прогнозу выбранного периода.
          </div>
        )}
      </div>
      {hasScheduleToSave ? (
        <div className="group fixed bottom-4 right-4 z-40 flex max-w-[calc(100vw-2rem)] items-center gap-3 overflow-hidden rounded-xl border border-slate-200/30 bg-white/15 px-2 py-2 opacity-55 shadow-lg backdrop-blur-md transition-all duration-200 hover:border-slate-200 hover:bg-white/95 hover:opacity-100 hover:shadow-2xl">
          <div className="hidden max-w-0 overflow-hidden whitespace-nowrap text-xs text-slate-600 opacity-0 transition-all duration-200 group-hover:max-w-[260px] group-hover:opacity-100 sm:block">
            <div className="font-semibold text-slate-900">
              {hasUnsavedScheduleChanges ? 'Есть несохраненные изменения' : 'График сохранен'}
            </div>
            <div className="truncate">
              {selectedWeekStart || computedDays[0]?.date || ''}{lastScheduleDate ? ` - ${lastScheduleDate}` : ''}
              {savedSchedule?.updated_at && !hasUnsavedScheduleChanges ? ` · ${new Date(savedSchedule.updated_at).toLocaleString('ru-RU')}` : ''}
            </div>
          </div>
          <button
            type="button"
            onClick={saveCurrentSchedule}
            disabled={!canSaveSchedule}
            className={`inline-flex h-10 w-10 items-center justify-center gap-2 overflow-hidden rounded-lg border px-0 text-sm font-semibold shadow-sm transition-all duration-200 group-hover:w-40 group-hover:px-4 ${
              canSaveSchedule
                ? 'border-slate-400/40 bg-slate-900/10 text-slate-800 group-hover:border-slate-900 group-hover:bg-slate-900 group-hover:text-white'
                : 'cursor-not-allowed border-slate-200/60 bg-white/25 text-slate-400 group-hover:bg-white/80 group-hover:text-slate-500'
            }`}
          >
            <Save size={16} className="shrink-0" />
            <span className="max-w-0 overflow-hidden whitespace-nowrap opacity-0 transition-all duration-200 group-hover:max-w-[120px] group-hover:opacity-100">
              {isSavingSchedule ? 'Сохранение...' : 'Сохранить'}
            </span>
          </button>
        </div>
      ) : null}
      {splitPreview ? (
        <div
          className="pointer-events-none fixed z-50 rounded-md bg-slate-950 px-2 py-1 text-xs font-semibold text-white shadow-lg"
          style={{
            left: Number(splitPreview.x || 0) + 12,
            top: Number(splitPreview.y || 0) + 12,
          }}
        >
          {formatTime(splitPreview.minute)}
        </div>
      ) : null}
    </div>
  );
};

export default ResourceSchedulePlanner;
