/**
 * Heavy56 C store.
 * - SEO JSON-LD offer truth: a quote/on-request product (price
 *   null in the public payload) advertised an Offer at price 0
 *   InStock (Number(null) === 0); a combo-unavailable /
 *   schedule-closed / stock-dead product advertised InStock; a
 *   bakery product was a MenuItem; the offer currency ignored the
 *   product's own currency.
 */
import { describe, it, expect } from "vitest";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, resolve } from "node:path";
import { seoItemOffer, seoItemType } from "../seoOffer";

const here = dirname(fileURLToPath(import.meta.url));
const src = (rel) => readFileSync(resolve(here, rel), "utf8");
const dish = (extra = {}) => ({
  name: "Creme", price: "40.00", effective_price: "40.00",
  currency: "MAD", is_available: true, ...extra,
});

describe("Heavy56c SEO offer truth", () => {
  it("quote/on-request hidden price gets no zero-price offer", () => {
    expect(seoItemOffer(dish({ price: null, effective_price: null }),
      "https://x.test/item")).toBeNull();
    expect(seoItemOffer(dish({ selling_mode: "quote", price: "0.00" }),
      "https://x.test/item")).toBeNull();
    expect(seoItemOffer(dish({ price_visibility: "on_request" }),
      "https://x.test/item")).toBeNull();
  });

  it("unorderable products advertise OutOfStock, live ones InStock", () => {
    const url = "https://x.test/item";
    expect(seoItemOffer(dish({ combo_unavailable: true }), url)
      .availability).toBe("https://schema.org/OutOfStock");
    expect(seoItemOffer(dish({ is_schedule_available: false }), url)
      .availability).toBe("https://schema.org/OutOfStock");
    expect(seoItemOffer(dish({ stock_qty: 0 }), url)
      .availability).toBe("https://schema.org/OutOfStock");
    expect(seoItemOffer(dish({ is_available: false }), url)
      .availability).toBe("https://schema.org/OutOfStock");
    expect(seoItemOffer(dish(), url).availability)
      .toBe("https://schema.org/InStock");
    expect(seoItemOffer(dish({ stock_qty: 3 }), url).availability)
      .toBe("https://schema.org/InStock");
  });

  it("happy-hour price, own currency and bakery product type", () => {
    const offer = seoItemOffer(dish({
      price: "50.00", effective_price: "40.00",
      happy_hour: { percent_off: 20 }, currency: "EUR",
    }), "https://x.test/item");
    expect(offer.price).toBe(40);
    expect(offer.priceCurrency).toBe("EUR");
    expect(seoItemType("bakery")).toBe("Product");
    expect(seoItemType("grocery")).toBe("Product");
    expect(seoItemType("restaurant")).toBe("MenuItem");
    expect(seoItemType("cafe")).toBe("MenuItem");
    expect(seoItemType("")).toBe("MenuItem");
  });

  it("useSeoMeta wires the shared offer truth", () => {
    const page = src("../../composables/useSeoMeta.js");
    expect(page).toContain("seoItemOffer(dishObj, canonical)");
    expect(page).toContain("seoItemType(businessType)");
    expect(page).not.toContain("Number(dishObj.price)");
  });
});
