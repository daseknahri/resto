// Wave D-B delivery helpers (pure, defensive against the parallel backend).
//
// Contract coded against (integration adapts if BE names differ):
//   job.status may add "arrived" | "returning" | "returned", or the same
//   facts may arrive as flags: arrived_at, return_started_at / returning_at,
//   returned_at. Payload extras: amount_due, whatsapp_customer_url,
//   whatsapp_restaurant_url, no_show { eligible_at, wait_seconds,
//   contact_attempts, payout_if_declared }, min_payout_applied,
//   return_payout, handover_required / requires_handover_code.
import { toWhatsappUrl } from "./phone";

export const PRE_PICKUP_STATUSES = ["assigned", "at_restaurant"];
export const POST_PICKUP_STATUSES = ["picked_up", "arrived"];
export const TERMINAL_JOB_STATUSES = ["delivered", "failed", "cancelled", "returned"];

const num = (v) => {
  if (v === null || v === undefined || v === "") return null;
  const n = Number(String(v).replace(",", "."));
  return Number.isFinite(n) ? n : null;
};

export const isArrived = (job) =>
  Boolean(job) && (job.status === "arrived" || Boolean(job.arrived_at));
export const isReturning = (job) =>
  Boolean(job) &&
  (job.status === "returning" || Boolean(job.return_started_at || job.returning_at));
export const isReturned = (job) =>
  Boolean(job) && (job.status === "returned" || Boolean(job.returned_at));
export const isPrePickup = (job) => Boolean(job) && PRE_PICKUP_STATUSES.includes(job.status);
export const isPostPickup = (job) =>
  Boolean(job) && (POST_PICKUP_STATUSES.includes(job.status) || isArrived(job)) && !isReturning(job) && !isReturned(job);

/** Explicit amount still to collect at the door (after partials/wallet). */
export function amountDue(job) {
  if (!job) return 0;
  const explicit = num(job.amount_due);
  if (explicit !== null) return Math.max(0, explicit);
  if (job.collect_cash) return Math.max(0, num(job.order_total) ?? 0);
  return 0;
}

export function changeDue(tendered, due) {
  const t = num(tendered);
  const d = num(due);
  if (t === null || d === null) return null;
  return Math.round((t - d) * 100) / 100;
}

/** Explicit cash-close state; an omitted amount is never "full" by default. */
export function cashCloseState(collected, due, refused = false) {
  if (refused) return "refused";
  const c = num(collected);
  const d = num(due) ?? 0;
  if (c === null) return null;
  if (c <= 0) return d > 0 ? "refused" : "full";
  return c >= d ? "full" : "partial";
}

export const REQUIRED_CONTACT_ATTEMPTS = 2;
export const DEFAULT_NO_SHOW_WAIT_SECONDS = 600;

/**
 * No-show evidence snapshot. Eligible only from arrived, after the wait,
 * with >= REQUIRED_CONTACT_ATTEMPTS logged attempts. `localAttempts` is the
 * driver's optimistic tap count (merged by max, never double-counted down).
 */
export function noShowEvidence(job, { now = Date.now(), localAttempts = 0 } = {}) {
  const ns = job?.no_show || {};
  const arrivedAt = job?.arrived_at || ns.arrived_at || null;
  const arrivedMs = arrivedAt ? Date.parse(arrivedAt) : NaN;
  const waitSeconds =
    num(ns.wait_seconds) ?? num(job?.no_show_wait_seconds) ?? DEFAULT_NO_SHOW_WAIT_SECONDS;
  const eligibleAtRaw = ns.eligible_at || job?.no_show_eligible_at || null;
  const eligibleMs = eligibleAtRaw
    ? Date.parse(eligibleAtRaw)
    : Number.isFinite(arrivedMs)
      ? arrivedMs + waitSeconds * 1000
      : NaN;
  const waitedSeconds = Number.isFinite(arrivedMs)
    ? Math.max(0, Math.floor((now - arrivedMs) / 1000))
    : 0;
  const waitElapsed = Number.isFinite(eligibleMs) ? now >= eligibleMs : false;
  const serverAttempts =
    num(ns.contact_attempts) ?? num(job?.contact_attempts) ?? num(job?.contact_attempt_count) ?? 0;
  const contactAttempts = Math.max(serverAttempts, localAttempts || 0);
  const attemptsMet = contactAttempts >= REQUIRED_CONTACT_ATTEMPTS;
  const arrived = isArrived(job);
  return {
    arrived,
    arrivedAt,
    waitedSeconds,
    waitSeconds,
    remainingSeconds: Number.isFinite(eligibleMs)
      ? Math.max(0, Math.ceil((eligibleMs - now) / 1000))
      : waitSeconds,
    waitElapsed,
    contactAttempts,
    requiredAttempts: REQUIRED_CONTACT_ATTEMPTS,
    attemptsMet,
    eligible: arrived && waitElapsed && attemptsMet,
    payout: num(ns.payout_if_declared) ?? num(job?.no_show_payout) ?? num(job?.driver_payout),
  };
}

export function whatsappLink(job, target) {
  if (!job) return "";
  const explicit = target === "customer" ? job.whatsapp_customer_url : job.whatsapp_restaurant_url;
  if (explicit) return explicit;
  const phone = target === "customer" ? job.customer_phone : job.restaurant_phone;
  return phone ? toWhatsappUrl(phone) : "";
}

export function telLink(job, target) {
  const phone = target === "customer" ? job?.customer_phone : job?.restaurant_phone;
  return phone ? `tel:${phone}` : "";
}

/** New-endpoint 404/409 = feature not live yet / state moved on: toast, no crash. */
export const isFeatureUnavailable = (err) => [404, 409].includes(err?.response?.status);

export const HANDOVER_ERROR_CODES = new Set([
  "handover_code_required",
  "bad_handover_code",
  "invalid_handover_code",
  "handover_required",
  "handover_override_required",
]);

export const handoverRequired = (job) =>
  Boolean(job?.handover_required || job?.requires_handover_code || job?.handover_code_required);

/**
 * Poll cadence: WS live + idle => >=60s safety net; active work stays fast;
 * hidden tab pauses idle polling (active-job safety keeps a slow beat);
 * consecutive failures back off exponentially (capped).
 */
export function nextPollMs({ active = false, wsConnected = false, hidden = false, failCount = 0 } = {}) {
  if (hidden && !active) return null; // paused; visibilitychange re-ticks
  let base = active ? 5000 : wsConnected ? 60000 : 15000;
  if (hidden && active) base = 30000;
  const backoff = Math.min(2 ** Math.max(0, failCount), 8);
  return Math.min(base * backoff, active ? 60000 : 240000);
}

/** Normalize assign-candidate payloads of several plausible shapes. */
export function normalizeDriverCandidates(data) {
  const rows = Array.isArray(data)
    ? data
    : data?.candidates || data?.drivers || data?.results || [];
  if (!Array.isArray(rows)) return [];
  return rows
    .map((r) => {
      const d = r?.driver && typeof r.driver === "object" ? { ...r.driver, ...r } : r;
      const id = d?.driver_id ?? d?.id;
      if (id === null || id === undefined) return null;
      return {
        id,
        name: d.name || d.driver_name || d.phone || `#${id}`,
        phone: d.phone || "",
        online: Boolean(d.is_online ?? d.online ?? d.is_driver_online),
        distanceKm: num(d.distance_km ?? d.distance),
        cashHeld: num(d.cash_held ?? d.cashHeld),
        rating: num(d.rating ?? d.avg_rating ?? d.average_rating),
        vehicle: d.vehicle || d.vehicle_type || "",
      };
    })
    .filter(Boolean)
    .sort((a, b) => Number(b.online) - Number(a.online) || (a.distanceKm ?? 1e9) - (b.distanceKm ?? 1e9));
}

/** Driver routes re-auth by phone OTP, never the staff sign-in. */
export function sessionExpiryRedirect(pathname, search = "") {
  const next = encodeURIComponent(`${pathname || "/driver"}${search || ""}`);
  if (/^\/driver(\/|$)/.test(pathname || "")) {
    return `/account?next=${next}&expired=1&auth=phone`;
  }
  return `/signin?next=${next}&expired=1`;
}

export const safeReturnPath = (next) =>
  typeof next === "string" && next.startsWith("/") && !next.startsWith("//") ? next : "";
