/**
 * Heavy56 C store: SEO JSON-LD per-item offer truth.
 *
 * The dish-page structured data built its Offer inline: a
 * quote/on-request product (price null in the public payload)
 * advertised price 0 InStock (Number(null) === 0), a
 * combo-unavailable / schedule-closed / stock-dead product
 * advertised InStock, a bakery product was a MenuItem, and the
 * currency ignored the product's own currency. Pure helpers so
 * the truth is unit-provable; useSeoMeta wires them.
 */

const PRODUCT_VERTICALS = new Set([
  "bakery", "grocery", "retail", "pharmacy", "other",
]);

export function seoItemType(businessType) {
  return PRODUCT_VERTICALS.has(String(businessType || "").trim())
    ? "Product"
    : "MenuItem";
}

function priceNumber(value) {
  if (value === null || value === undefined) return null;
  if (typeof value === "string" && !value.trim()) return null;
  const n = Number(value);
  return Number.isFinite(n) && n >= 0 ? n : null;
}

export function seoItemOffer(dishObj, url) {
  if (!dishObj || typeof dishObj !== "object") return null;
  // Quote/service + on-request rows hide their price by design:
  // no Offer at all beats a fabricated free/in-stock offer.
  if (dishObj.selling_mode === "quote"
      || dishObj.selling_mode === "service"
      || dishObj.price_visibility === "on_request") {
    return null;
  }
  const price = priceNumber(dishObj.price);
  if (price === null) return null;
  const effective = priceNumber(dishObj.effective_price);
  const rawPrice = dishObj.happy_hour && effective !== null
      && effective < price
    ? effective
    : price;
  const stock = dishObj.stock_qty;
  const outOfStock = dishObj.is_available === false
    || dishObj.combo_unavailable === true
    || dishObj.is_schedule_available === false
    || (typeof stock === "number" && Number.isFinite(stock) && stock <= 0);
  const currency = typeof dishObj.currency === "string"
      && dishObj.currency.trim()
    ? dishObj.currency.trim()
    : "MAD";
  return {
    "@type": "Offer",
    price: rawPrice,
    priceCurrency: currency,
    availability: outOfStock
      ? "https://schema.org/OutOfStock"
      : "https://schema.org/InStock",
    url,
  };
}
