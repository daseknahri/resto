// Daily-readiness pure helpers (13 Dec 2026): Z-report driver/commission
// lines, driver earnings breakdown + cash-out net-of-held, truthful open
// state, offer-card net amounts, exception-job age/escalation, QR table
// context TTL. Framework-free so they unit-test without mounting.
//
// Contracts: fix-be-record.md (daily-readiness BE wave). Field aliases are
// tolerated so an older backend degrades to "no line shown", never to a
// wrong number: absent data returns null, and callers hide the row.

const num = (v) => {
  if (v === null || v === undefined || v === "") return null;
  const n = Number(v);
  return Number.isFinite(n) ? n : null;
};

const pickNum = (obj, keys) => {
  if (!obj || typeof obj !== "object") return null;
  for (const k of keys) {
    const n = num(obj[k]);
    if (n !== null) return n;
  }
  return null;
};

const round2 = (n) => Math.round(n * 100) / 100;

/**
 * Z-report extras (BE contract 5+6):
 *   collected: { cash, wallet, card, total }
 *   driver_cash: { held_total, held_by_driver: [{driver_id, driver_name,
 *     amount}], handins_today_total/count, pending_handins_total/count,
 *     cashouts_today_total/count }
 *   commission: { owed_total, accrued_today_total }
 *   unresolved: { returned, frozen, failed }
 * Till cash = collected cash minus driver-held COD still in drivers'
 * pockets (the Z collected-cash line includes driver-collected COD).
 * An explicit till_cash field, if the backend ever sends one, wins.
 */
export const zReportExtras = (report) => {
  if (!report || typeof report !== "object") return null;
  const collected = report.collected || {};
  const dc = report.driver_cash || report.driverCash || {};
  const commission = report.commission || {};
  const unresolved = report.unresolved || {};
  const cash = pickNum(collected, ["cash"]);
  const card = pickNum(collected, ["card", "card_total"]);
  const heldTotal = pickNum(dc, ["held_total", "held", "cash_held", "total_held"]);
  const heldByDriver = (Array.isArray(dc.held_by_driver) ? dc.held_by_driver : [])
    .map((row) => ({
      driverId: row?.driver_id ?? row?.id ?? null,
      driverName: row?.driver_name || row?.name || "",
      amount: pickNum(row, ["amount", "held", "cash_held"]) ?? 0,
    }))
    .filter((row) => row.amount > 0)
    .sort((a, b) => b.amount - a.amount);
  const explicitTill = pickNum(report, ["till_cash"]) ?? pickNum(dc, ["till_cash"]);
  const tillCash =
    explicitTill !== null
      ? explicitTill
      : cash !== null && heldTotal !== null
        ? Math.max(0, round2(cash - heldTotal))
        : null;
  return {
    card,
    heldTotal,
    heldByDriver,
    tillCash,
    handinsTodayTotal: pickNum(dc, ["handins_today_total", "handins_today"]),
    handinsTodayCount: pickNum(dc, ["handins_today_count"]),
    pendingHandinsTotal: pickNum(dc, ["pending_handins_total", "pending_total"]),
    pendingHandinsCount: pickNum(dc, ["pending_handins_count", "pending_count"]),
    cashoutsTodayTotal: pickNum(dc, ["cashouts_today_total", "cashouts_today"]),
    cashoutsTodayCount: pickNum(dc, ["cashouts_today_count"]),
    commissionOwed: pickNum(commission, ["owed_total", "owed", "outstanding_total"]),
    commissionAccruedToday: pickNum(commission, ["accrued_today_total", "accrued_today"]),
    unresolvedReturned: pickNum(unresolved, ["returned"]) ?? 0,
    unresolvedFrozen: pickNum(unresolved, ["frozen"]) ?? 0,
    unresolvedFailed: pickNum(unresolved, ["failed"]) ?? 0,
    hasDriverCash: heldTotal !== null || heldByDriver.length > 0,
    hasCommission:
      pickNum(commission, ["owed_total", "owed", "outstanding_total"]) !== null ||
      pickNum(commission, ["accrued_today_total", "accrued_today"]) !== null,
  };
};

/**
 * Driver earnings breakdown (BE contract 7): earned_today includes
 * delivered + return/no-show + tips; the split rides as
 * return_no_show_today / tips_today. Cash-out is blocked above
 * available - COD held (net), error cashout_exceeds_net_of_cod_held.
 */
export const earningsBreakdown = (earnings, cashHeld) => {
  if (!earnings || typeof earnings !== "object") return null;
  const earnedToday = pickNum(earnings, ["earned_today"]) ?? 0;
  const returnNoShowToday =
    pickNum(earnings, ["return_no_show_today", "return_noshow_today", "return_no_show"]) ?? 0;
  const tipsToday = pickNum(earnings, ["tips_today", "tip_today", "tips"]) ?? 0;
  const deliveredToday = Math.max(0, round2(earnedToday - returnNoShowToday - tipsToday));
  const available = pickNum(earnings, ["available"]) ?? 0;
  const held =
    num(cashHeld) ?? pickNum(earnings, ["cash_held", "cod_held", "cashHeld"]) ?? 0;
  const cashoutMin = pickNum(earnings, ["cashout_min", "cash_out_min"]) ?? 0;
  const netCashoutMax = Math.max(0, round2(available - held));
  return {
    earnedToday,
    deliveredToday,
    returnNoShowToday,
    tipsToday,
    hasBreakdown: returnNoShowToday > 0 || tipsToday > 0,
    available,
    cashHeld: held,
    cashoutMin,
    netCashoutMax,
    // Held COD eats into (or wipes out) what can be cashed out now.
    cashoutReducedByHeld: held > 0 && netCashoutMax < available,
    cashoutBlockedByHeld: held > 0 && netCashoutMax < cashoutMin && available >= cashoutMin,
  };
};

/**
 * Truthful open state for the owner dashboard badge. is_open_now (server,
 * hours/closure/manual) wins; orders_paused_until in the future means
 * busy-paused even when "open". Reason is for the sub-line only.
 */
export const openState = (profile, nowMs = Date.now()) => {
  const p = profile || {};
  const manualOpen = p.is_open !== false;
  const pausedUntilRaw = p.orders_paused_until || p.paused_until || null;
  const pausedUntilMs = pausedUntilRaw ? Date.parse(pausedUntilRaw) : NaN;
  const busyPaused = Number.isFinite(pausedUntilMs) && pausedUntilMs > nowMs;
  const serverOpenNow =
    typeof p.is_open_now === "boolean" ? p.is_open_now : null;
  const isOpenNow = serverOpenNow !== null ? serverOpenNow && !busyPaused : manualOpen && !busyPaused;
  let reason = "open";
  if (!isOpenNow) {
    if (busyPaused) reason = "paused";
    else if (!manualOpen) reason = "manual";
    else if (p.is_closure_today || p.closure_today || p.closed_reason === "closure") reason = "closure";
    else if (p.closed_reason === "hours" || serverOpenNow === false) reason = "hours";
    else reason = "closed";
  }
  return {
    isOpenNow,
    manualOpen,
    busyPaused,
    pausedUntil: busyPaused ? pausedUntilRaw : null,
    reason,
  };
};

/**
 * Offer-card amounts (BE contract 7): net COD due (after wallet/partial)
 * and effective (min-floored) payout. Never show gross order_total as
 * cash-to-collect when a net figure exists.
 */
export const offerAmounts = (offer) => {
  if (!offer || typeof offer !== "object") return { amountDue: null, effectivePayout: null, tip: null };
  const fb = offer.fee_breakdown || {};
  let amountDue = pickNum(offer, ["amount_due", "cod_amount", "cod_amount_due", "cash_due"]);
  if (amountDue === null) {
    const total = pickNum(offer, ["order_total", "total"]);
    const paid = pickNum(offer, ["amount_paid", "wallet_amount_paid", "paid_amount"]) ?? 0;
    if (total !== null) amountDue = Math.max(0, round2(total - paid));
  }
  let effectivePayout = pickNum(offer, [
    "driver_payout_effective",
    "effective_payout",
    "payout_effective",
  ]) ?? pickNum(fb, ["driver_payout_effective", "effective_payout"]);
  if (effectivePayout === null) {
    const raw = pickNum(offer, ["driver_payout", "payout"]) ?? pickNum(fb, ["driver_payout"]);
    const floor = pickNum(offer, ["min_payout", "minimum_payout", "payout_floor"]);
    effectivePayout = raw !== null && floor !== null ? Math.max(raw, floor) : raw;
  }
  const tip = pickNum(offer, ["tip_amount", "tip"]);
  return { amountDue, effectivePayout, tip };
};

/** Age of an exception job (frozen/returned) + escalation level. */
export const exceptionAge = (job, nowMs = Date.now()) => {
  if (!job || typeof job !== "object") return { minutes: null, level: "none" };
  const stamp =
    job.frozen_at ||
    job.returned_at ||
    job.return_confirmed_at ||
    job.failed_at ||
    job.updated_at ||
    job.created_at ||
    null;
  const ms = stamp ? Date.parse(stamp) : NaN;
  if (!Number.isFinite(ms)) return { minutes: null, level: "none" };
  const minutes = Math.max(0, Math.floor((nowMs - ms) / 60000));
  const level = minutes >= 120 ? "critical" : minutes >= 30 ? "warn" : "fresh";
  return { minutes, level };
};

// QR table context: a scanned table is a same-visit fact, not a permanent
// identity. 4h covers a long meal; cart items get 24h.
export const TABLE_CONTEXT_TTL_MS = 4 * 60 * 60 * 1000;
export const CART_TTL_MS = 24 * 60 * 60 * 1000;

export const isStaleTimestamp = (savedAtMs, ttlMs, nowMs = Date.now()) => {
  const saved = num(savedAtMs);
  if (saved === null || saved <= 0) return true; // unknown age = stale
  return nowMs - saved > ttlMs;
};
