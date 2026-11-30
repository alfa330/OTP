/*
 * Ночные смены «Основы ОП» в аукционе (владелец 30.11.2026): «ночные смены 20*08 и 21*09
 * нужно сделать чтобы их нельзя было взять по частям, только полная смена определенным
 * людям, в настройках аукциона сделать такую возможность, остальные смены можно брать
 * частями во время аукциона».
 *
 * Правило держит сервер (Database._is_shift_auction_whole_night и
 * _require_shift_auction_night_access_tx); здесь — то, что нужно экрану, чтобы не
 * показывать доступным то, что сервер отвергнет.
 */

// Выбор «Кто берёт ночные смены» в настройках прогона и его «i» — по строке на вариант.
export const AUCTION_NIGHT_ACCESS_OPTIONS = [
  { value: 'all', label: 'Все участники' },
  { value: 'selected', label: 'Только выбранные' },
];

export const AUCTION_NIGHT_ACCESS_HINT_LINES = [
  'Все участники — ночную смену может взять любой участник аукциона, но только целиком.',
  'Только выбранные — ночную смену берут лишь отмеченные люди, остальным она видна серой.',
];

// Соседние дни по календарю: ±1 сутки от даты смены — по ним «две ночи подряд нельзя».
// Считаем в UTC: прежний расчёт брал местную полночь и переводил её в UTC через
// toISOString, и восточнее Гринвича (Казахстан, +5) выходило на сутки раньше — для ночи
// 01.12 соседями оказывались 29.11 и 01.12. Экран гасил не ту ночь, а соседнюю оставлял
// доступной, и сервер отказывал уже по нажатию (найдено на стенде IC-1 30.11.2026).
export const auctionAdjacentDates = (dateStr) => {
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(dateStr || ''));
  if (!match) return [];
  const base = Date.UTC(Number(match[1]), Number(match[2]) - 1, Number(match[3]));
  if (!Number.isFinite(base)) return [];
  const shift = (days) => new Date(base + days * 86400000).toISOString().slice(0, 10);
  return [shift(-1), shift(1)];
};

// Ночи направления так, как их пишут в графиках: «20*08 и 21*09».
export const formatAuctionNightShiftLabels = (nightShifts) => {
  const part = (value) => {
    const [hours, minutes] = String(value || '').slice(0, 5).split(':');
    return minutes && minutes !== '00' ? `${hours}/${minutes}` : (hours || '');
  };
  const labels = (Array.isArray(nightShifts) ? nightShifts : [])
    .filter((night) => night?.start && night?.end)
    .map((night) => `${part(night.start)}*${part(night.end)}`);
  if (labels.length <= 1) return labels[0] || '';
  return `${labels.slice(0, -1).join(', ')} и ${labels[labels.length - 1]}`;
};

// Ночь, которую берут только целиком: из свободных кусков смены остаётся лишь вся
// смена — иначе окно добора предложило бы взять её частью.
export const keepWholeAuctionClaimOption = (option) => {
  if (!option) return option;
  const availableSegments = (option.availableSegments || []).filter((segment) => segment.isFull);
  const recommendedSegment = availableSegments[0] || null;
  return {
    ...option,
    availableSegments,
    recommendedSegment,
    canClaim: Boolean(recommendedSegment),
    isPartial: false,
    wholeOnly: true
  };
};
