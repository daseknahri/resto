// Heavy24 A — Phase2 shop catalogue helpers (pure).
// selling_mode: piece (fixed unit) | weight (price per kg, estimated
// total + tolerance) | quote/service (request-only, never cart-priced).

export const SELLING_MODES = ["piece", "weight", "quote", "service"];

export function sellingModeOf(dish) {
  const mode = String(dish?.selling_mode || "piece").trim().toLowerCase();
  return SELLING_MODES.includes(mode) ? mode : "piece";
}

export function isWeightMode(dish) {
  return sellingModeOf(dish) === "weight";
}

export function isQuoteMode(dish) {
  const mode = sellingModeOf(dish);
  return mode === "quote" || mode === "service";
}

/** Cover + gallery, deduped, blanks dropped, max 9 (cover + 8). */
export function galleryImages(dish) {
  const urls = [];
  for (const raw of [dish?.image_url, ...(dish?.gallery_urls || [])]) {
    const url = String(raw || "").trim();
    // Heavy24 C: legacy rows may carry script/data URLs — never render.
    if (/^(javascript|data|vbscript):/i.test(url)) continue;
    if (url && !urls.includes(url)) urls.push(url);
  }
  return urls.slice(0, 9);
}

export function variantAvailable(option) {
  if (!option) return false;
  if (option.is_available === false) return false;
  if (option.stock_qty != null && Number(option.stock_qty) <= 0) return false;
  return true;
}

const round2 = (n) => Math.round((n + Number.EPSILON) * 100) / 100;

/** Estimated weight line + tolerance band (mirrors backend shop_pricing). */
export function estimateWeightLine(pricePerKg, qtyKg, tolerancePct = 10) {
  const price = Math.max(0, Number(pricePerKg) || 0);
  const qty = Math.max(0, Number(qtyKg) || 0);
  const rawPct = Number(tolerancePct ?? 10);
  const pct = Number.isFinite(rawPct) ? Math.max(0, Math.min(rawPct, 50)) : 10;
  const estimated = round2(price * qty);
  return {
    estimated,
    low: round2((estimated * (100 - pct)) / 100),
    high: round2((estimated * (100 + pct)) / 100),
    tolerancePct: pct,
  };
}

/** Snap a kg qty to the dish step, respecting the minimum. */
export function snapWeightQty(dish, qtyKg) {
  const step = Number(dish?.unit_step) > 0 ? Number(dish.unit_step) : 0.25;
  const minimum = Number(dish?.min_qty) > 0 ? Number(dish.min_qty) : step;
  // Heavy24 C: legacy min may not be a step multiple — first sellable
  // qty is the minimum rounded UP to a step, never the raw minimum
  // (backend refuses a non-multiple).
  const effectiveMin = Math.ceil(minimum / step - 1e-9) * step;
  const qty = Number(qtyKg) || effectiveMin;
  const snapped = Math.round(qty / step) * step;
  return Math.round(Math.max(effectiveMin, snapped) * 1000) / 1000;
}
