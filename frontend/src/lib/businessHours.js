const HOURS_LOCALES = ["en", "fr", "ar"];

export const WEEKDAY_KEYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"];

const DAY_LABELS = {
  en: {
    mon: "Monday",
    tue: "Tuesday",
    wed: "Wednesday",
    thu: "Thursday",
    fri: "Friday",
    sat: "Saturday",
    sun: "Sunday",
  },
  fr: {
    mon: "Lundi",
    tue: "Mardi",
    wed: "Mercredi",
    thu: "Jeudi",
    fri: "Vendredi",
    sat: "Samedi",
    sun: "Dimanche",
  },
  ar: {
    mon: "الاثنين",
    tue: "الثلاثاء",
    wed: "الأربعاء",
    thu: "الخميس",
    fri: "الجمعة",
    sat: "السبت",
    sun: "الأحد",
  },
};

const DAY_SHORT_LABELS = {
  en: {
    mon: "Mon",
    tue: "Tue",
    wed: "Wed",
    thu: "Thu",
    fri: "Fri",
    sat: "Sat",
    sun: "Sun",
  },
  fr: {
    mon: "Lun",
    tue: "Mar",
    wed: "Mer",
    thu: "Jeu",
    fri: "Ven",
    sat: "Sam",
    sun: "Dim",
  },
  ar: {
    mon: "الإثنين",
    tue: "الثلاثاء",
    wed: "الأربعاء",
    thu: "الخميس",
    fri: "الجمعة",
    sat: "السبت",
    sun: "الأحد",
  },
};

const normalizeLocaleCode = (value) => {
  const normalized = String(value || "en").trim().toLowerCase();
  const primary = normalized.split("-", 1)[0];
  return HOURS_LOCALES.includes(primary) ? primary : "en";
};

const isTimeValue = (value) => /^(?:[01]\d|2[0-3]):[0-5]\d$/.test(String(value || "").trim());

export const createDefaultBusinessHoursEntry = (overrides = {}) => ({
  enabled: Boolean(overrides.enabled),
  open: isTimeValue(overrides.open) ? String(overrides.open).trim() : "09:00",
  close: isTimeValue(overrides.close) ? String(overrides.close).trim() : "18:00",
});

export const createEmptyBusinessHoursSchedule = () =>
  Object.fromEntries(WEEKDAY_KEYS.map((day) => [day, createDefaultBusinessHoursEntry()]));

export const normalizeBusinessHoursSchedule = (value) => {
  const base = createEmptyBusinessHoursSchedule();
  if (!value || typeof value !== "object" || Array.isArray(value)) return base;

  WEEKDAY_KEYS.forEach((day) => {
    const raw = value[day];
    if (!raw || typeof raw !== "object" || Array.isArray(raw)) return;
    base[day] = createDefaultBusinessHoursEntry(raw);
  });

  return base;
};

export const hasEnabledBusinessHours = (schedule) =>
  WEEKDAY_KEYS.some((day) => Boolean(schedule?.[day]?.enabled));

export const formatBusinessHoursRows = (schedule, locale) => {
  const resolvedLocale = normalizeLocaleCode(locale);
  const normalizedSchedule = normalizeBusinessHoursSchedule(schedule);
  return WEEKDAY_KEYS.map((day) => {
    const entry = normalizedSchedule[day];
    return {
      key: day,
      label: DAY_LABELS[resolvedLocale][day],
      shortLabel: DAY_SHORT_LABELS[resolvedLocale][day],
      enabled: Boolean(entry.enabled),
      value: entry.enabled ? `${entry.open} - ${entry.close}` : "",
    };
  });
};

export const formatBusinessHoursSummary = (schedule, locale) => {
  const resolvedLocale = normalizeLocaleCode(locale);
  const rows = formatBusinessHoursRows(schedule, resolvedLocale).filter((row) => row.enabled && row.value);
  if (!rows.length) return "";

  const groups = [];
  rows.forEach((row) => {
    const previous = groups[groups.length - 1];
    if (previous && previous.value === row.value && previous.endIndex + 1 === WEEKDAY_KEYS.indexOf(row.key)) {
      previous.endKey = row.key;
      previous.endIndex = WEEKDAY_KEYS.indexOf(row.key);
      return;
    }
    groups.push({
      startKey: row.key,
      endKey: row.key,
      endIndex: WEEKDAY_KEYS.indexOf(row.key),
      value: row.value,
    });
  });

  return groups
    .map((group) => {
      const start = DAY_SHORT_LABELS[resolvedLocale][group.startKey];
      const end = DAY_SHORT_LABELS[resolvedLocale][group.endKey];
      const dayLabel = group.startKey === group.endKey ? start : `${start}-${end}`;
      return `${dayLabel} ${group.value}`;
    })
    .join(" | ");
};

export const buildBusinessHoursSummaries = (schedule) =>
  Object.fromEntries(HOURS_LOCALES.map((locale) => [locale, formatBusinessHoursSummary(schedule, locale)]));

// ── Runtime open/close helpers ────────────────────────────────────────────────

/** Map JS getDay() (0=Sun..6=Sat) to WEEKDAY_KEYS index. */
const jsWeekdayToKey = (jsDay) => WEEKDAY_KEYS[jsDay === 0 ? 6 : jsDay - 1];

export const getCurrentDayKey = () => jsWeekdayToKey(new Date().getDay());

const currentHHMM = () => {
  const now = new Date();
  return `${String(now.getHours()).padStart(2, "0")}:${String(now.getMinutes()).padStart(2, "0")}`;
};

/**
 * Returns true if the current time falls inside today's configured hours.
 * Returns null when no schedule is configured (unknown state).
 */
export const isCurrentlyOpenBySchedule = (schedule) => {
  if (!schedule || !Object.keys(schedule).length) return null;
  const normalized = normalizeBusinessHoursSchedule(schedule);
  const entry = normalized[getCurrentDayKey()];
  if (!entry?.enabled || !entry.open || !entry.close) return false;
  const now = currentHHMM();
  return now >= entry.open && now < entry.close;
};

/** Returns today's closing time string (e.g. "22:00") or null if unavailable. */
export const getTodayClosingTime = (schedule) => {
  if (!schedule || !Object.keys(schedule).length) return null;
  const normalized = normalizeBusinessHoursSchedule(schedule);
  const entry = normalized[getCurrentDayKey()];
  return entry?.enabled && entry.close ? entry.close : null;
};

/**
 * THE single source of truth for the binary OPEN/CLOSED display verdict.
 *
 * Prefers the server's authoritative, tenant-local boolean `profile.is_open_now`
 * (it already honors is_open + is_menu_temporarily_disabled + ClosureDate + the
 * weekly business_hours_schedule, in the restaurant's own timezone). Only when
 * that field is absent (older payloads / safety) does it fall back to the legacy
 * client-side derivation, which evaluates the schedule against the VISITOR's
 * browser clock and is therefore wrong across timezones — hence last-resort only.
 *
 * Every storefront open/closed *display* surface should consume this so they all
 * agree. Note: getNextOpenInfo / getTodayClosingTime / isCurrentlyOpenBySchedule
 * remain LABEL helpers ("opens at X", "closes at Y"); only this binary verdict is
 * centralized here.
 */
export const isRestaurantOpenNow = (profile) => {
  if (typeof profile?.is_open_now === "boolean") return profile.is_open_now;
  if (profile?.is_open === false) return false;
  const schedule = profile?.business_hours_schedule;
  if (schedule && Object.keys(schedule).length) {
    if (isCurrentlyOpenBySchedule(schedule) === false) return false;
  }
  return true;
};

// ── Closed-now ORDERING gates (mirror the backend order gate) ─────────────────
//
// The backend (menu/views.py _is_restaurant_currently_open) lets the weekly
// SCHEDULE win for an IMMEDIATE order and 409s "restaurant_closed", while
// SCHEDULED (order-ahead) pickup/delivery BYPASS the gate. Dine-in (table QR)
// has no scheduling, so it can only order while open-now. These helpers keep the
// storefront from building un-checkout-able carts by mirroring that rule on the
// SAME verdict the display surfaces use (isRestaurantOpenNow).

/**
 * Can the customer add this item to the cart right now?
 *
 * Dine-in (table context) is immediate-only — when closed-now it cannot order at
 * all, so block the add. Pickup/delivery stay addable even when closed-now
 * because order-ahead (scheduled) checkout is still valid for them.
 */
export const canAddToCartNow = ({ profile, isTableContext }) => {
  if (isTableContext && !isRestaurantOpenNow(profile)) return false;
  return true;
};

/**
 * Can an IMMEDIATE (non-scheduled) order be placed right now?
 *
 * Mirrors the backend immediate-order gate: only when open-now. Scheduled
 * pickup/delivery is handled separately (it bypasses this) and must NOT be
 * blocked by closed-now.
 */
export const canPlaceImmediateOrderNow = (profile) => isRestaurantOpenNow(profile);

/**
 * Classify the cart's closed-now ordering state so Place Order can react before
 * the backend 409s. Returns one of:
 *   - "open"       — open-now OR a valid scheduled order → Place Order proceeds.
 *   - "blocked"    — closed-now + immediate + no order-ahead escape (dine-in,
 *                    or a shopper who cannot schedule: menu-only WhatsApp
 *                    guests and signed-out carts have no schedule UI).
 *   - "schedule"   — closed-now + immediate + pickup/delivery + scheduling
 *                    actually available → steer to schedule.
 *
 * A SCHEDULED order (isScheduled) is always "open" here regardless of closed-now
 * — that is the order-ahead path the backend itself allows for pickup/delivery.
 * canSchedule defaults true (marketplace always offers scheduling); Cart passes
 * its real canSchedule so menu-only/guest shoppers are not steered to a
 * "Schedule for later" button that does nothing.
 */
export const classifyClosedOrderState = ({ profile, isTableContext, isScheduled, canSchedule = true }) => {
  if (isScheduled) return "open";
  if (canPlaceImmediateOrderNow(profile)) return "open";
  return isTableContext || !canSchedule ? "blocked" : "schedule";
};

/** Returns the next opening day/time, or null if none found in the week. */
export const getNextOpenInfo = (schedule, locale = "en") => {
  if (!schedule || !Object.keys(schedule).length) return null;
  const normalized = normalizeBusinessHoursSchedule(schedule);
  const resolvedLocale = normalizeLocaleCode(locale);
  const todayIdx = WEEKDAY_KEYS.indexOf(getCurrentDayKey());
  for (let i = 1; i <= 7; i++) {
    const idx = (todayIdx + i) % 7;
    const dayKey = WEEKDAY_KEYS[idx];
    const entry = normalized[dayKey];
    if (entry?.enabled && entry.open) {
      return {
        dayKey,
        dayLabel: i === 1 ? null : DAY_SHORT_LABELS[resolvedLocale][dayKey],
        openTime: entry.open,
        isTomorrow: i === 1,
      };
    }
  }
  return null;
};
