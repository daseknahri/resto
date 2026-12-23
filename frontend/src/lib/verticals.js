/**
 * Canonical vertical taxonomy — frontend mirror of backend/accounts/verticals.py.
 * See KEPOLI_ACCOUNT_ARCHITECTURE.md §3. Keep the maps in sync with the backend.
 *
 * A "vertical" is a consumer-facing service line. The ids here match the
 * services.js registry ids and the backend VERTICALS_ENABLED tokens, so this is
 * the single place the frontend resolves a tenant business_type or a ride kind
 * to a vertical. pharmacy is its OWN vertical token (not folded into shops).
 */

export const FOOD = 'food';
export const SHOPS = 'shops';
export const PHARMACY = 'pharmacy';
export const RIDES = 'rides';
export const COURIER = 'courier';
export const DRIVER = 'driver';

// ── Business-type taxonomy (mirror of tenancy.Profile.BusinessType) ──
// Single FE source for shop/food branching so vocabulary, delivery
// wording, marketplace lenses and allergen/cuisine gating cannot drift.
export const BUSINESS_TYPES = [
  'restaurant', 'cafe', 'bakery', 'grocery', 'retail', 'pharmacy', 'other',
];
export const SHOP_BUSINESS_TYPES = ['bakery', 'grocery', 'retail', 'pharmacy', 'other'];

const _normType = (bt) => String(bt || '').trim().toLowerCase();

/**
 * Shop wording/capabilities apply to shop types AND to any unknown
 * non-blank type (fail closed, mirroring the backend). Blank/missing
 * stays restaurant: legacy rows predate business_type.
 */
export function isShopBusinessType(businessType) {
  const bt = _normType(businessType);
  if (!bt) return false;
  return bt !== 'restaurant' && bt !== 'cafe';
}

/** Allergen declarations/filters only make sense for food-ish types. */
export function showsAllergens(businessType) {
  const bt = _normType(businessType);
  return !bt || ['restaurant', 'cafe', 'bakery', 'grocery'].includes(bt);
}

/** Cuisine type only for restaurant/cafe (blank = legacy restaurant). */
export function showsCuisine(businessType) {
  const bt = _normType(businessType);
  return !bt || bt === 'restaurant' || bt === 'cafe';
}

