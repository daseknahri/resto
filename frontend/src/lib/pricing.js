/**
 * Platform pricing — three tiers (user decisions 14 + 19 Dec 2026,
 * TTC ruling 1 Jan 2027): menu + WhatsApp 99 MAD TTC/mo, online
 * ordering 149 MAD TTC/mo (decided-for-start), full POS 249 MAD
 * TTC/mo. Client pays the printed number; TVA inside, never added.
 * Those seed prices live on
 * the backend Plan rows; this module never invents a price.
 *
 * Prices come from the backend (GET /api/public/plans/, owner-editable
 * in the Django admin) keyed by EXTERNAL plan code: "basic" = menu-only
 * (internal DB code "starter"), "pro" = full POS. The API returning the
 * raw internal code was the mismatch that showed "Price TBD" on every
 * landing card (16 Dec completeness hunt P0-2); the backend now
 * externalizes codes and this module also tolerates a legacy "starter"
 * key so an older API can never blank the prices again.
 *
 * Sellability (21 Dec 2026 P0-3): a tier is sellable only when the live
 * row is active AND carries a positive price. Pausing a tier
 * (is_active=false) or clearing its price makes it not sellable on
 * every surface — Soon badge + disabled CTA on Home, disabled card on
 * LeadCapture, can_request=false in owner billing. There is NO
 * founding-price fallback: a null price displays as Price TBD, never
 * as the old 99/149/249 the operator just cleared, and a tier with no
 * live row at all (unseeded / API unreachable) is not sellable either.
 */

export const PRICING_PLANS = [
  {
    code: "basic",
    period: "monthly",
    recommended: true,
  },
  {
    code: "growth",
    period: "monthly",
    recommended: false,
  },
  {
    code: "pro",
    period: "monthly",
    recommended: false,
  },
];

/** Legacy internal code -> external code (defensive; API already externalizes). */
const LEGACY_CODE_ALIASES = { starter: "basic" };

export function normalizePlanCode(code) {
  const raw = String(code || "").trim().toLowerCase();
  return LEGACY_CODE_ALIASES[raw] || raw;
}

/**
 * Resolve display pricing + sellability for one tier from the live API
 * map. `isSellable` is the single rule every surface keys on;
 * `notSellableReason` is "plan_inactive" | "plan_unpriced" |
 * "plan_unavailable" | null, mirroring the backend reason codes.
 */
export function resolvePlanPricing(livePricing, code) {
  const key = normalizePlanCode(code);
  const live =
    livePricing?.[key] ||
    livePricing?.[code] ||
    (key === "basic" ? livePricing?.starter : null) ||
    null;
  if (!live) {
    return {
      price: null,
      currency: "MAD",
      period: "monthly",
      isActive: false,
      isSellable: false,
      notSellableReason: "plan_unavailable",
      priceStatus: "tbd_placeholder",
      source: "none",
    };
  }
  const rawPrice = live.price_monthly;
  const numericPrice =
    rawPrice === null || rawPrice === undefined || rawPrice === ""
      ? NaN
      : Number(rawPrice);
  const hasPrice = Number.isFinite(numericPrice) && numericPrice > 0;
  const isActive = live.is_active !== false;
  // Harden23 A: mirror the backend sellability rule in full
  // (tenancy.tiering.plan_not_sellable_reason): EUR / non-monthly
  // tiers are not sellable either, and /api/public/plans/ already
  // sends is_sellable + not_sellable_reason -- trust that verdict
  // when present so no surface invents its own. Legacy payloads
  // without it recompute the same rule from currency/period.
  const currency = String(live.currency || "MAD").trim().toUpperCase();
  const period = String(live.billing_period || "monthly").trim().toLowerCase();
  const recomputedReason = !isActive
    ? "plan_inactive"
    : currency !== "MAD"
      ? "plan_currency_unsupported"
      : period !== "monthly"
        ? "plan_period_unsupported"
        : !hasPrice
          ? "plan_unpriced"
          : null;
  const notSellableReason =
    typeof live.is_sellable === "boolean"
      ? live.is_sellable
        ? null
        : live.not_sellable_reason || recomputedReason || "plan_unavailable"
      : recomputedReason;
  return {
    // A priced-but-inactive tier still shows its price (badged Soon);
    // an unpriced tier shows no price at all — never a fallback.
    price: hasPrice ? String(rawPrice) : null,
    currency: live.currency || "MAD",
    period: live.billing_period || "monthly",
    isActive,
    isSellable: notSellableReason === null,
    notSellableReason,
    // price_status from the API (tenancy.tiering): P2 149 is
    // decided_for_start (19 Dec 2026) and shows with no TBD label;
    // only a future tbd_placeholder tier gets the "(Price TBD)" suffix.
    priceStatus: live.price_status || "decided",
    source: "live",
  };
}

/** Trial/grace length from the public-plans payload (server truth:
 * TRIAL_DAYS is env-configurable 1..90, so no surface may hardcode
 * 14/7 -- signup learned this in newwork23 B, landing/blog in
 * heavy24 D). Falls back to the seeded defaults only until the
 * payload lands. */
export function trialDaysFromPricing(livePricing) {
  const row = Object.values(livePricing || {})[0];
  return Number(row?.trial_days) > 0 ? Number(row.trial_days) : 14;
}

export function graceDaysFromPricing(livePricing) {
  const row = Object.values(livePricing || {})[0];
  return row?.grace_days !== undefined && Number.isFinite(Number(row.grace_days))
    ? Number(row.grace_days)
    : 7;
}

/** "99.00" -> "99", "99.50" -> "99.50" (seed prices read as whole MAD). */
export function formatPlanPrice(price) {
  if (price === null || price === undefined || price === "") return null;
  const num = Number(price);
  if (!Number.isFinite(num)) return String(price);
  return Number.isInteger(num) ? String(num) : num.toFixed(2);
}

/**
 * Fetch live pricing from the backend.
 * Returns a map of { externalCode -> { price_monthly, currency,
 * billing_period, is_active, is_sellable, not_sellable_reason } }.
 * Falls back to an empty map on network error (surfaces then treat
 * every tier as not sellable instead of selling at a guessed price).
 */
export async function fetchPlanPricing() {
  try {
    const res = await fetch("/api/public/plans/", { credentials: "omit" });
    if (!res.ok) return {};
    const data = await res.json();
    if (!Array.isArray(data)) return {};
    return Object.fromEntries(data.map((p) => [normalizePlanCode(p.code), p]));
  } catch {
    return {};
  }
}

export default PRICING_PLANS;
