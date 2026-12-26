/**
 * Heavy57 C: SEO business JSON-LD truth (pure helpers for
 * useSeoMeta). An unknown non-blank business_type is a shop
 * (fail closed, mirroring isShopBusinessType and the PWA
 * manifest category), not a Restaurant; only food types carry
 * hasMenu; opening-hours specs, priceRange and aggregateRating
 * only ship values schema.org can truthfully read.
 */

const BUSINESS_TYPE_SCHEMA_MAP = {
  restaurant: "Restaurant",
  cafe: "CafeOrCoffeeShop",
  bakery: "Bakery",
  grocery: "GroceryStore",
  retail: "Store",
  pharmacy: "Pharmacy",
  other: "Store",
};

const FOOD_TYPES = new Set(["restaurant", "cafe", "bakery"]);

const normType = (businessType) =>
  String(businessType || "").trim().toLowerCase();

export function seoBusinessType(businessType) {
  const bt = normType(businessType);
  if (!bt) return "Restaurant";
  return BUSINESS_TYPE_SCHEMA_MAP[bt] || "Store";
}

export function seoHasMenu(businessType) {
  const bt = normType(businessType);
  return !bt || FOOD_TYPES.has(bt);
}

// schema.org day map for openingHoursSpecification (mirrors the
// mon/tue... keys in Profile.business_hours_schedule).
const SCHEMA_WEEKDAY = {
  mon: "Monday",
  tue: "Tuesday",
  wed: "Wednesday",
  thu: "Thursday",
  fri: "Friday",
  sat: "Saturday",
  sun: "Sunday",
};

const TIME_RE = /^([01]\d|2[0-3]):[0-5]\d$/;

export function seoOpeningHours(schedule) {
  if (!schedule || typeof schedule !== "object") return [];
  const specs = [];
  Object.entries(schedule).forEach(([day, entry]) => {
    const dayName = SCHEMA_WEEKDAY[day];
    if (!dayName || !entry || typeof entry !== "object") return;
    if (entry.enabled !== true) return;
    const opens = String(entry.open || "").trim();
    const closes = String(entry.close || "").trim();
    // Invalid clock text and a zero-length window are not hours
    // Google can read; an overnight close (02:00) stays valid.
    if (!TIME_RE.test(opens) || !TIME_RE.test(closes)) return;
    if (opens === closes) return;
    specs.push({
      "@type": "OpeningHoursSpecification",
      dayOfWeek: `https://schema.org/${dayName}`,
      opens,
      closes,
    });
  });
  return specs;
}

// Map the profile price_tier (1-4 or "$".."$$$$") to a schema.org
// priceRange. Anything wider is not a tier the profile can hold.
export function seoPriceRange(priceTier) {
  const raw = String(priceTier ?? "").trim();
  if (!raw) return "";
  if (/^\${1,4}$/.test(raw)) return raw;
  const n = Number(raw);
  if (Number.isInteger(n) && n >= 1 && n <= 4) return "$".repeat(n);
  return "";
}

export function seoAggregateRating(summary) {
  if (!summary || typeof summary !== "object") return null;
  const average = Number(summary.average);
  const count = Number(summary.count);
  if (!Number.isFinite(average) || average < 1 || average > 5) {
    return null;
  }
  if (!Number.isInteger(count) || count <= 0) return null;
  return {
    "@type": "AggregateRating",
    ratingValue: average,
    reviewCount: count,
  };
}
