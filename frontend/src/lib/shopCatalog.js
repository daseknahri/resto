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

// Heavy33 C: backend refuses control chars in gallery URLs.
function hasControlChar(text) {
  for (const ch of text) {
    const code = ch.codePointAt(0);
    if (code < 32 || code === 127) return true;
  }
  return false;
}

// Heavy39 C: one safe-URL shape for cover/gallery/variant/cart
// thumbnails. Non-strings (legacy object rows stringified to
// "[object Object]"), over-long (>500, backend refuses), script/
// data/blob/file schemes and whitespace/quote/backslash/control
// are malformed, not photos.
function safeGalleryUrl(raw) {
  if (typeof raw !== "string") return "";
  const url = raw.trim();
  if (!url || url.length > 500) return "";
  if (/^(javascript|data|vbscript|blob|file):/i.test(url)) return "";
  if (/[\s"'<>\\]/.test(url) || hasControlChar(url)) return "";
  return url;
}

/** Cover + gallery, deduped, blanks dropped, max 9 (cover + 8). */
export function galleryImages(dish) {
  const urls = [];
  // Heavy32 C: a legacy string gallery_urls spread into single chars.
  const gallery = Array.isArray(dish?.gallery_urls) ? dish.gallery_urls : [];
  for (const raw of [dish?.image_url, ...gallery]) {
    const url = safeGalleryUrl(raw);
    if (url && !urls.includes(url)) urls.push(url);
  }
  return urls.slice(0, 9);
}

export function variantAvailable(option) {
  if (!option) return false;
  if (option.is_available === false) return false;
  // Heavy32 C: garbage stock ("abc"/NaN) read as available.
  if (option.stock_qty != null
      && (!Number.isFinite(Number(option.stock_qty))
        || Number(option.stock_qty) <= 0)) return false;
  return true;
}

/**
 * Heavy36 C: a cart-line thumbnail URL that is safe to render and
 * persist (same refusal shape as galleryImages: script/data schemes,
 * whitespace/quote/backslash/control are malformed, not photos).
 * Returns "" for anything unsafe or over-long.
 */
export function safeImageUrl(raw) {
  return safeGalleryUrl(raw);
}

/**
 * Heavy36 C marketplace sold-out parity: a product whose own stock
 * is exhausted, whose required variant group has no live variant, or
 * with a dead required flat variant can never be ordered -- it must
 * read sold out before the sheet/checkout refuses. Optional groups
 * and optional variants never block. Untracked stock (null) is fine;
 * garbage stock reads sold out like variantAvailable.
 */
export function dishSoldOutByStock(dish) {
  if (!dish) return false;
  if (dish.stock_qty != null
      && (!Number.isFinite(Number(dish.stock_qty))
        || Number(dish.stock_qty) <= 0)) return true;
  for (const grp of dish.option_groups || []) {
    if (Number(grp?.min_select) > 0
        && !(grp.options || []).some((opt) => variantAvailable(opt))) {
      return true;
    }
  }
  return (dish.options || []).some(
    (opt) => opt?.is_required && !variantAvailable(opt));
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

export function weightStepOf(dish) {
  return Number(dish?.unit_step) > 0 ? Number(dish.unit_step) : 0.25;
}

export function weightMinOf(dish) {
  return snapWeightQty(dish, Number(dish?.min_qty) > 0 ? Number(dish.min_qty) : weightStepOf(dish));
}

/** Step a kg qty up/down one unit_step, never below the sellable min. */
export function nextWeightQty(dish, currentKg, direction) {
  const step = weightStepOf(dish);
  const current = snapWeightQty(dish, Number(currentKg) || weightMinOf(dish));
  const next = current + (direction < 0 ? -step : step);
  return snapWeightQty(dish, next);
}

/** 0.5 -> "0.5", 1.25 -> "1.25", 2 -> "2" (no trailing zeros). */
export function formatWeightQty(qtyKg) {
  const qty = Math.round((Number(qtyKg) || 0) * 1000) / 1000;
  return String(qty);
}

/** First sellable variant, or null when every variant is dead. */
export function firstAvailableOption(options) {
  return (options || []).find((opt) => variantAvailable(opt)) || null;
}

/**
 * Store-A clothing: the product cannot be ordered at all when a
 * required variant group has no live variant left (every size/colour
 * sold out) or a required flat variant is dead — cards must read
 * sold out, not orderable-then-refused. Optional groups never block.
 */
export function dishVariantsSoldOut(dish) {
  if (!dish || typeof dish !== "object") return false;
  const groups = Array.isArray(dish.option_groups) ? dish.option_groups : [];
  for (const group of groups) {
    if (Number(group?.min_select) > 0
        && !firstAvailableOption(Array.isArray(group?.options) ? group.options : [])) {
      return true;
    }
  }
  const flat = Array.isArray(dish.options) ? dish.options : [];
  return flat.some((opt) => opt?.is_required && !variantAvailable(opt));
}

/** First safe per-variant photo among the selected variants, or "". */
export function selectedVariantImage(options) {
  for (const opt of Array.isArray(options) ? options : []) {
    const url = safeGalleryUrl(opt?.image_url);
    if (url) return url;
  }
  return "";
}

/**
 * Heavy39 C: the selected variant's photo LEADS the product gallery
 * (deduped, max 9) so it is a real thumbnail the customer can tap
 * away from and back to -- before, the variant photo overrode the
 * hero permanently and gallery thumbs never changed the picture.
 * Full per-variant galleries still need a DishOption gallery field
 * (migration + design); this is the single-photo union.
 */
export function variantGalleryImages(dish, options) {
  const variant = selectedVariantImage(options);
  const urls = galleryImages(dish);
  if (!variant) return urls;
  return [variant, ...urls.filter((url) => url !== variant)].slice(0, 9);
}

function parseVariantAxis(raw) {
  const parts = Array.isArray(raw) ? raw : String(raw || "").split(/[,;\n]/);
  const seen = new Set();
  const out = [];
  for (const part of parts) {
    const value = String(part || "").trim().replace(/\s+/g, " ");
    const key = value.toLowerCase();
    if (!value || seen.has(key)) continue;
    seen.add(key);
    out.push(value);
  }
  return out;
}

function variantSkuPart(raw) {
  return String(raw || "")
    .normalize("NFD").replace(/[\u0300-\u036f]/g, "")
    .toUpperCase().replace(/[^A-Z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "");
}

/**
 * Store-A clothing: size x colour matrix rows for ONE required
 * variant group, so each combination carries its own stock/SKU/
 * price (two separate size+colour groups cannot track combination
 * stock). Existing names are skipped, so re-generating after adding
 * a size only appends the missing combinations. Capped at 200 rows.
 */
export function variantMatrixRows(sizes, colors, opts = {}) {
  const sizeList = parseVariantAxis(sizes);
  const colorList = parseVariantAxis(colors);
  const existing = new Set(
    (Array.isArray(opts.existingNames) ? opts.existingNames : [])
      .map((n) => String(n || "").trim().toLowerCase()).filter(Boolean));
  // Heavy39 C: boolean/array knobs coerced (true -> stock 1 /
  // price 1 MAD); only a number or numeric string is a knob, and
  // the absolute price clamps to the backend Decimal(8,2) max.
  const knob = (raw) => (
    (typeof raw === "number" || (typeof raw === "string" && raw.trim()))
    && Number.isFinite(Number(raw)) ? Number(raw) : null);
  const stockRaw = knob(opts.stockQty);
  const stock = stockRaw != null
    ? Math.max(0, Math.trunc(stockRaw)) : null;
  const priceRaw = knob(opts.priceAbsolute);
  const price = priceRaw != null
    ? Math.min(999999.99, Math.max(0, priceRaw)) : null;
  const prefix = variantSkuPart(opts.skuPrefix);
  const rows = [];
  const combos = [];
  if (sizeList.length && colorList.length) {
    for (const size of sizeList) for (const color of colorList) combos.push([size, color]);
  } else {
    for (const value of [...sizeList, ...colorList]) combos.push([value]);
  }
  for (const combo of combos) {
    if (rows.length >= 200) break;
    const name = combo.join(" / ");
    if (existing.has(name.toLowerCase())) continue;
    const skuParts = [prefix, ...combo.map(variantSkuPart)].filter(Boolean);
    rows.push({
      name,
      sku: prefix ? skuParts.join("-").slice(0, 64) : "",
      stock_qty: stock,
      price_absolute: price,
    });
  }
  return rows;
}

/**
 * Heavy38 C: matrix bulk price edit - apply one absolute price to
 * every variant of a product (grouped + flat options) so a clothing
 * matrix reprices in one tap instead of row by row. Invalid/empty/
 * negative price changes nothing. Returns variants updated.
 */
export function applyVariantBulkPrice(dish, price) {
  if (!dish || typeof dish !== "object") return 0;
  // Heavy39 C: true -> 1 MAD, "  "/[] -> 0 (free) repriced every
  // variant; over the backend Decimal(8,2) max made every variant
  // unsavable. Only a number / numeric string within range applies.
  if (!((typeof price === "number"
        || (typeof price === "string" && price.trim()))
      && Number.isFinite(Number(price))
      && Number(price) >= 0 && Number(price) <= 999999.99)) return 0;
  const value = Math.round(Number(price) * 100) / 100;
  let count = 0;
  const apply = (opts) => {
    for (const opt of Array.isArray(opts) ? opts : []) {
      if (opt && typeof opt === "object") {
        opt.price_absolute = value;
        count += 1;
      }
    }
  };
  apply(dish.options);
  for (const group of Array.isArray(dish.option_groups)
      ? dish.option_groups : []) {
    apply(group?.options);
  }
  return count;
}

/** Append gallery URLs deduped, capped at max (backend holds max 8). */
export function appendGalleryUrls(existing, urls, max = 8) {
  // Heavy33 C: a legacy string gallery spread into single chars.
  return normalizeGalleryUrls([
    ...(Array.isArray(existing) ? existing : []),
    ...(Array.isArray(urls) ? urls : []),
  ], max);
}

/** Largest on-step kg qty the backend accepts (max 999, step multiple). */
function weightCap(step) {
  return Math.round(Math.floor(999 / step + 1e-9) * step * 1000) / 1000;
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
  // Heavy33 C: the 999 kg backend max landed off-step / above max
  // (step 0.4 snapped 5000 to 1000) — cap on-step, like pack qty.
  const cap = Math.max(effectiveMin, weightCap(step));
  return Math.round(Math.min(cap, Math.max(effectiveMin, snapped)) * 1000) / 1000;
}

/** Heavy27 C: seed fields for a fractional-kg cart line, or null. */
export function weightLineFields(dish) {
  if (!isWeightMode(dish)) return null;
  return {
    selling_mode: "weight",
    qty: 1,
    qty_decimal: weightMinOf(dish),
    unit_step: weightStepOf(dish),
    min_qty: weightMinOf(dish),
  };
}

/** Real amount of a cart line: kg for weight lines, pieces otherwise. */
export function lineQtyAmount(line) {
  return line?.qty_decimal != null ? Number(line.qty_decimal) : Number(line?.qty) || 0;
}

/**
 * Step a cart line one tap. Weight lines move by unit_step kg (removing
 * at the minimum); piece lines move by 1 (cap 99). Returns the new
 * {qty, qty_decimal}, or null when the line should be removed.
 */
export function stepLineQty(line, direction) {
  if (line?.qty_decimal != null) {
    const step = Number(line.unit_step) > 0 ? Number(line.unit_step) : 0.25;
    const min = Number(line.min_qty) > 0 ? Number(line.min_qty) : step;
    const current = Number(line.qty_decimal) || min;
    if (direction < 0 && current <= min + 1e-9) return null;
    // Heavy33 C: cap on-step <= 999 kg, never the raw 999.
    const cap = Math.max(min, weightCap(step));
    const next = Math.round(Math.min(Math.max(current + direction * step, min), cap) * 1000) / 1000;
    return { qty: 1, qty_decimal: next };
  }
  const qty = Number(line?.qty) || 1;
  // Heavy29 C R1: pack lines step by pack_step_qty, floor pack_min_qty.
  const packStep = wholePackKnob(line?.pack_step_qty) || 1;
  const packMin = wholePackKnob(line?.pack_min_qty) || 1;
  if (direction < 0 && qty <= packMin) return null;
  // Heavy32 C: the 999 cap landed off-step (996 + step 6 -> 999),
  // which checkout refuses; cap at the largest on-step qty <= 999.
  const cap = Math.floor(999 / packStep) * packStep;
  return { qty: Math.min(cap, Math.max(packMin, qty + direction * packStep)),
    qty_decimal: null };
}

/** Move a gallery photo one slot; never wraps, never mutates. */
export function moveGalleryUrl(urls, index, direction) {
  const out = Array.isArray(urls) ? [...urls] : [];
  const target = index + direction;
  if (index < 0 || index >= out.length || target < 0 || target >= out.length) return out;
  [out[index], out[target]] = [out[target], out[index]];
  return out;
}

/** Catalogue search incl. dish + variant SKU/barcode (owner truth). */
export function dishMatchesSearch(dish, query) {
  const q = String(query || "").trim().toLowerCase();
  if (!q) return true;
  const values = [
    dish?.name, dish?.description, dish?.slug,
    dish?.attributes?.sku, dish?.attributes?.barcode, dish?.attributes?.brand,
    dish?.attributes?.unit,
  ];
  // Heavy33 C: legacy non-array options/groups crashed the search.
  for (const opt of Array.isArray(dish?.options) ? dish.options : []) {
    values.push(opt?.sku, opt?.barcode, opt?.name, opt?.brand, opt?.unit_label);
  }
  for (const grp of Array.isArray(dish?.option_groups) ? dish.option_groups : []) {
    for (const opt of Array.isArray(grp?.options) ? grp.options : []) {
      values.push(opt?.sku, opt?.barcode, opt?.name, opt?.brand, opt?.unit_label);
    }
  }
  return values.filter(Boolean).some((v) => String(v).toLowerCase().includes(q));
}

/** Heavy28 C: merge a picked kg amount into an existing kg line. */
export function mergeWeightQty(dish, existingKg, addKg) {
  const base = Number(existingKg) > 0 ? snapWeightQty(dish, Number(existingKg)) : 0;
  const add = Number(addKg) > 0 ? snapWeightQty(dish, Number(addKg)) : weightMinOf(dish);
  if (!base) return add;
  // Heavy33 C: merged kg cap on-step <= 999 (raw 999 refused).
  const step = Number(dish?.unit_step) > 0 ? Number(dish.unit_step) : 0.25;
  return Math.round(Math.min(base + add, Math.max(base, weightCap(step))) * 1000) / 1000;
}

/**
 * Duplicate SKU/barcode report over loaded dishes (mirrors backend
 * menu.shop_codes.find_duplicate_codes). Report only — whether
 * duplicates are refused is an owner decision, nothing blocks here.
 */
export function findDuplicateCodes(dishes) {
  const seen = new Map();
  const add = (source, sku, barcode) => {
    for (const [field, raw] of [["sku", sku], ["barcode", barcode]]) {
      const code = String(raw ?? "").trim().toLowerCase();
      if (!code) continue;
      const key = `${field}:${code}`;
      if (!seen.has(key)) seen.set(key, { field, code, sources: [] });
      const entry = seen.get(key);
      // Heavy31 C: rows, not labels - same-named rows sharing a
      // code are a real duplicate (mirrors backend shop_codes).
      entry.sources.push(source);
    }
  };
  // Heavy39 C: legacy non-array dishes/options/groups crashed the
  // report (dishMatchesSearch got the same guard in Heavy33 C).
  for (const dish of Array.isArray(dishes) ? dishes : []) {
    const name = String(dish?.name || "").trim() || "?";
    add(name, dish?.attributes?.sku, dish?.attributes?.barcode);
    for (const opt of Array.isArray(dish?.options) ? dish.options : []) {
      add(`${name} / ${String(opt?.name || "").trim() || "?"}`, opt?.sku, opt?.barcode);
    }
    for (const grp of Array.isArray(dish?.option_groups) ? dish.option_groups : []) {
      for (const opt of Array.isArray(grp?.options) ? grp.options : []) {
        add(`${name} / ${String(opt?.name || "").trim() || "?"}`, opt?.sku, opt?.barcode);
      }
    }
  }
  return [...seen.values()]
    .filter((e) => e.sources.length > 1)
    .sort((a, b) => a.field.localeCompare(b.field) || a.code.localeCompare(b.code));
}

/** Gallery URLs: trim, drop unsafe/whitespace, dedupe, cap (backend max 8). */
export function normalizeGalleryUrls(urls, max = 8) {
  const out = [];
  // Heavy32 C: a string iterated into single-char "URLs".
  for (const raw of Array.isArray(urls) ? urls : []) {
    const url = safeGalleryUrl(raw);
    if (url && !out.includes(url)) out.push(url);
  }
  return out.slice(0, max);
}

/** A variant row carries data worth saving (sku-only rows included). */
export function variantHasData(option) {
  if (!option) return false;
  return Boolean(
    String(option.name || "").trim()
    || Number(option.price_delta || 0) !== 0
    || option.is_required === true
    || Number(option.max_select || 1) !== 1
    || String(option.sku || "").trim()
    || String(option.barcode || "").trim()
    || (option.price_absolute != null && option.price_absolute !== "")
    || String(option.brand || "").trim()
    || String(option.unit_label || "").trim()
    || String(option.image_url || "").trim()
    || (option.stock_qty != null && option.stock_qty !== "")
    || option.is_available === false,
  );
}

/** Heavy29 C R1: price on request = quote path, never cart-priced. */
export function isPriceOnRequest(dish) {
  return String(dish?.price_visibility || "").trim().toLowerCase() === "on_request";
}

/**
 * Heavy35 C Magic R1: a cart line that is a quote request, not a
 * priced line (price-on-request or quote/service selling mode).
 * Such lines ride the cart to the WhatsApp handoff (which already
 * renders quote lines with no price/total); they never contribute
 * to cart totals and direct checkout must not take them.
 */
export function isQuoteLine(line) {
  return isPriceOnRequest(line) || isQuoteMode(line);
}

/**
 * Seed fields for a quote-request cart line, or null for a priced
 * dish. Price is forced to 0 (the stored price is hidden by design
 * and must never anchor the customer); pack rules ride along so
 * the stepper keeps B2B pack quantities sellable.
 */
export function quoteLineFields(dish) {
  if (!isQuoteLine(dish)) return null;
  const pack = packLineFields(dish);
  return {
    price: 0,
    price_visibility: isPriceOnRequest(dish) ? "on_request" : "public",
    selling_mode: sellingModeOf(dish),
    pack_min_qty: pack ? pack.pack_min_qty : null,
    pack_step_qty: pack ? pack.pack_step_qty : null,
  };
}

/**
 * Heavy29 C R1: absolute variant price replaces the base; other
 * options add their delta (mirrors backend price_line_options).
 */
export function variantUnitPrice(basePrice, options) {
  const opts = Array.isArray(options) ? options : [];
  // Heavy33 C: a garbage absolute ("abc") priced the line at 0 (free)
  // and a negative total displayed as-is; only a finite absolute
  // replaces the base, and the unit price never goes below zero.
  const absolute = opts.find(
    (o) => o?.price_absolute != null && o.price_absolute !== ""
      && Number.isFinite(Number(o.price_absolute)));
  let unit = absolute ? Number(absolute.price_absolute)
    : Number(basePrice) || 0;
  for (const opt of opts) {
    if (opt !== absolute) {
      unit += Number(opt?.price_delta) || 0;
    }
  }
  return Math.max(0, Math.round(unit * 100) / 100);
}

/** Display price of one variant: absolute (full) or delta (extra). */
export function optionDisplayPrice(option) {
  if (option?.price_absolute != null && option.price_absolute !== ""
      && Number.isFinite(Number(option.price_absolute))) {
    return { amount: Math.max(0, Number(option.price_absolute)), absolute: true };
  }
  return { amount: Number(option?.price_delta) || 0, absolute: false };
}

// Heavy33 C: fractional legacy pack knobs (2.5) snapped to a
// fractional piece qty checkout refuses; packs are whole numbers.
const wholePackKnob = (raw) => {
  const value = Number(raw);
  return Number.isInteger(value) && value > 0 ? value : null;
};

export function packStepOf(dish) {
  return wholePackKnob(dish?.pack_step_qty) || 1;
}

export function packMinOf(dish) {
  return wholePackKnob(dish?.pack_min_qty) || packStepOf(dish);
}

export function hasPackRules(dish) {
  return packStepOf(dish) > 1 || packMinOf(dish) > 1;
}

/** Snap a piece qty to pack min/step (backend refuses off-step). */
export function snapPackQty(dish, qty) {
  const step = packStepOf(dish);
  const minimum = packMinOf(dish);
  const raw = Number(qty) > 0 ? Number(qty) : minimum;
  const snapped = Math.round(raw / step) * step;
  // Heavy32 C: cap on-step (999 % step != 0 was refused at checkout).
  const cap = Math.max(minimum, Math.floor(999 / step) * step);
  return Math.min(cap, Math.max(minimum, snapped));
}

/** Seed fields for a pack cart line, or null when no pack rules. */
export function packLineFields(dish) {
  if (!hasPackRules(dish) || isWeightMode(dish)) return null;
  return {
    qty: snapPackQty(dish, packMinOf(dish)),
    pack_min_qty: packMinOf(dish),
    pack_step_qty: packStepOf(dish),
  };
}
