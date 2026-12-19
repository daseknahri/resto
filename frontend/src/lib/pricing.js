/**
 * Platform pricing — founding tiers (user decisions 14 + 19 Dec 2026,
 * config only, no billing launch): menu + WhatsApp 99 MAD/mo, online
 * ordering 149 MAD/mo (decided-for-start), full POS 249 MAD/mo.
 *
 * Prices come from the backend (GET /api/public/plans/, owner-editable in
 * the Django admin) keyed by EXTERNAL plan code: "basic" = menu-only
 * (internal DB code "starter"), "pro" = full POS. The API returning the
 * raw internal code was the mismatch that showed "Price TBD" on every
 * landing card (16 Dec completeness hunt P0-2); the backend now
 * externalizes codes and this module also tolerates a legacy "starter"
 * key so an older API can never blank the prices again.
 *
 * FOUNDING_PRICES is the decided-price fallback: if the API is unreachable
 * or a tier is unseeded, the landing / lead form still show 99 / 149 / 249
 * instead of "Price TBD". A live API price always wins over the fallback,
 * so changing the price in the admin changes every surface.
 */

export const FOUNDING_PRICES = {
  basic: { price_monthly: "99", currency: "MAD", billing_period: "monthly", price_status: "decided" },
  growth: { price_monthly: "149", currency: "MAD", billing_period: "monthly", price_status: "decided_for_start" },
  pro: { price_monthly: "249", currency: "MAD", billing_period: "monthly", price_status: "decided" },
};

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
 * Resolve display pricing for one tier: live API price first, founding
 * fallback second, null only for a tier with neither.
 */
export function resolvePlanPricing(livePricing, code) {
  const key = normalizePlanCode(code);
  const live =
    livePricing?.[key] ||
    livePricing?.[code] ||
    (key === "basic" ? livePricing?.starter : null) ||
    null;
  if (live && live.price_monthly !== null && live.price_monthly !== undefined && live.price_monthly !== "") {
    return {
      price: String(live.price_monthly),
      currency: live.currency || "MAD",
      period: live.billing_period || "monthly",
      isActive: live.is_active !== false,
      // price_status from the API (tenancy.tiering): P2 149 is
      // decided_for_start (19 Dec 2026) and shows with no TBD label;
      // only a future tbd_placeholder tier gets the "(Price TBD)" suffix.
      priceStatus: live.price_status || "decided",
      source: "live",
    };
  }
  const founding = FOUNDING_PRICES[key];
  if (founding) {
    return {
      price: founding.price_monthly,
      currency: founding.currency,
      period: founding.billing_period,
      isActive: live ? live.is_active !== false : true,
      priceStatus: founding.price_status || "decided",
      source: "founding",
    };
  }
  return { price: null, currency: "MAD", period: "monthly", isActive: false, priceStatus: "tbd_placeholder", source: "none" };
}

/** "99.00" -> "99", "99.50" -> "99.50" (founding prices read as whole MAD). */
export function formatPlanPrice(price) {
  if (price === null || price === undefined || price === "") return null;
  const num = Number(price);
  if (!Number.isFinite(num)) return String(price);
  return Number.isInteger(num) ? String(num) : num.toFixed(2);
}

/**
 * Fetch live pricing from the backend.
 * Returns a map of { externalCode -> { price_monthly, currency,
 * billing_period, is_active } }. Falls back to an empty map on network
 * error (surfaces then use FOUNDING_PRICES via resolvePlanPricing).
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
