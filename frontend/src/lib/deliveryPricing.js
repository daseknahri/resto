// Delivery-pricing primitives shared by the tenant storefront (Cart.vue) and the platform
// marketplace (MarketplaceMenuPage.vue). These were copied verbatim in both pages; extracting
// them here removes the drift risk on money/geo math. Pure functions — they mirror the backend
// (tenancy/delivery_pricing.valid_coord + tenancy/routing road-factor / avg-speed) so the client
// fee/ETA preview lines up with the server's authoritative figure.

// Straight-line → driven-distance multiplier (DELIVERY_ROAD_FACTOR, default 1.3 on the server).
export const ROAD_FACTOR = 1.3;

// Average driving speed for the travel-time estimate (matches backend tenancy/routing.AVG_SPEED_KMH).
export const AVG_SPEED_KMH = 22;

// Great-circle distance in km between two points, or null if any coordinate is non-finite.
export function haversineKm(lat1, lng1, lat2, lng2) {
  const toNum = (v) => (v === null || v === undefined || v === '' ? NaN : Number(v));
  const a1 = toNum(lat1), o1 = toNum(lng1), a2 = toNum(lat2), o2 = toNum(lng2);
  if (![a1, o1, a2, o2].every((n) => Number.isFinite(n))) return null;
  const R = 6371.0088;
  const rad = (d) => (d * Math.PI) / 180;
  const dLat = rad(a2 - a1);
  const dLng = rad(o2 - o1);
  const s =
    Math.sin(dLat / 2) ** 2 +
    Math.cos(rad(a1)) * Math.cos(rad(a2)) * Math.sin(dLng / 2) ** 2;
  return R * 2 * Math.asin(Math.min(1, Math.sqrt(s)));
}

// A coordinate is usable only if it's finite, in range, AND not the null-island (0,0) default a
// failed locate/geocode leaves behind — mirrors backend valid_coord.
export function validCoord(lat, lng) {
  const a = Number(lat), o = Number(lng);
  if (!Number.isFinite(a) || !Number.isFinite(o)) return false;
  if (a < -90 || a > 90 || o < -180 || o > 180) return false;
  return !(Math.abs(a) < 1e-6 && Math.abs(o) < 1e-6);
}

// Coerce a free-text / model coordinate field to a finite number, or null when blank/garbage.
// Used by the manual lat/lng inputs so an emptied field reads as "no coordinate" (not NaN/"")
// and never leaks an empty string into the order payload.
export function parseCoordinateValue(value) {
  if (value === null || value === undefined) return null;
  const raw = String(value).trim();
  if (!raw) return null;
  const number = Number(raw);
  return Number.isFinite(number) ? number : null;
}

// Best-effort extraction of {lat, lng} from a pasted map link (Google Maps @lat,lng or
// ?q=/ll=/destination=, and OpenStreetMap #map=z/lat/lng). Returns null when no in-range
// pair is found. This is the no-GPS fallback path shared by the tenant Cart and the
// marketplace checkout — a customer who denies geolocation can paste a link instead.
export function parseCoordinatesFromMapUrl(value) {
  const raw = String(value || "").trim();
  if (!raw) return null;
  let match = raw.match(/@(-?\d+(?:\.\d+)?),(-?\d+(?:\.\d+)?)/);
  if (!match) {
    match = raw.match(/[?&](?:q|query|ll|destination)=(-?\d+(?:\.\d+)?),(-?\d+(?:\.\d+)?)/i);
  }
  if (!match) {
    match = raw.match(/#map=\d+\/(-?\d+(?:\.\d+)?)\/(-?\d+(?:\.\d+)?)/i);
  }
  if (!match) return null;
  const lat = Number(match[1]);
  const lng = Number(match[2]);
  if (!Number.isFinite(lat) || !Number.isFinite(lng)) return null;
  if (lat < -90 || lat > 90 || lng < -180 || lng > 180) return null;
  return { lat: Number(lat.toFixed(6)), lng: Number(lng.toFixed(6)) };
}

// What a marketplace listing card may truthfully say about the delivery fee, before any address
// is known — mirrors which branch of tenancy/delivery_pricing.compute_delivery_fee the
// restaurant's config reaches:
//   per-km > 0 → 'distance': base + per-km × km, so the cheapest possible fee is `from` (= base;
//                0 means "priced by distance" with no floor worth quoting)
//   flat  > 0  → 'flat': that fee
//   otherwise  → 'free' (base alone is never charged without per-km)
//   explicit all-zero pricing → 'unconfigured': the backend refuses
//                checkout delivery (delivery_fee_unconfigured), so the
//                card must not advertise "Free delivery" (heavy57 C).
// `freeOver` (> 0) is the subtotal at which a paid delivery becomes free.
// True when a profile/restaurant payload EXPLICITLY carries delivery pricing
// fields and none is configured (flat, base and per-km all <= 0) — mirrors
// backend tenancy.delivery_pricing.delivery_pricing_configured, which now
// refuses direct-checkout delivery with 400 delivery_fee_unconfigured
// instead of silently charging fee 0. A payload without the pricing keys
// (older/partial shape) is NOT flagged: the backend refusal is the
// guarantee, this only hides a delivery option that cannot succeed.
// delivery_free_over alone does not count as configured.
export function deliveryFeeUnconfigured(p) {
  if (!p || typeof p !== 'object') return false;
  const fields = ['delivery_fee', 'delivery_base_fee', 'delivery_per_km'];
  if (!fields.some((f) => f in p)) return false;
  return fields.every((f) => !(Number(p[f]) > 0));
}

export function deliveryCardPricing(r) {
  if (deliveryFeeUnconfigured(r)) return { kind: 'unconfigured', freeOver: 0 };
  const flat = Number(r?.delivery_fee) || 0;
  const base = Number(r?.delivery_base_fee) || 0;
  const perKm = Number(r?.delivery_per_km) || 0;
  const freeOver = Math.max(0, Number(r?.delivery_free_over) || 0);
  if (perKm > 0) return { kind: 'distance', from: Math.max(0, base), freeOver };
  if (flat > 0) return { kind: 'flat', fee: flat, freeOver };
  return { kind: 'free', freeOver: 0 };
}
