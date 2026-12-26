/**
 * Heavy55 C store.
 * - Marketplace cart unavailable guard only knew sold-out / combo /
 *   schedule: a saved line whose product turned quote / on-request /
 *   stock-dead, or whose selected clothing variant died (or two
 *   absolute variants), stayed orderable until checkout refused it
 *   (heavy54 reorder truth never reached the live cart guard).
 * - Shop vocab round 10: closed toasts/labels read the Arabic
 *   "restaurant is closed" copy for shops (cartPage key); shops
 *   reuse the neutral dishPage closed copy, restaurant byte-identical.
 */
import { describe, it, expect } from "vitest";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, resolve } from "node:path";
import { cartLineUnavailable } from "../reorder";
import { currentlyClosedLabelKey } from "../deliveryVocab";

const here = dirname(fileURLToPath(import.meta.url));
const src = (rel) => readFileSync(resolve(here, rel), "utf8");
const dish = (slug, extra = {}) => ({
  slug, name: slug, price: 10, is_available: true, ...extra,
});
const line = (slug, extra = {}) => ({ slug, qty: 1, options: [], ...extra });

describe("Heavy55c marketplace cart guard truth", () => {
  it("flags lines checkout would refuse", () => {
    expect(cartLineUnavailable(line("a"), dish("a", { is_available: false }))).toBe(true);
    expect(cartLineUnavailable(line("a"), dish("a", { combo_unavailable: true }))).toBe(true);
    expect(cartLineUnavailable(line("a"), dish("a", { is_schedule_available: false }))).toBe(true);
    expect(cartLineUnavailable(line("a"), dish("a", { selling_mode: "quote" }))).toBe(true);
    expect(cartLineUnavailable(line("a"), dish("a", { selling_mode: "service" }))).toBe(true);
    expect(cartLineUnavailable(line("a"), dish("a", { price_visibility: "on_request" }))).toBe(true);
    expect(cartLineUnavailable(line("a"), dish("a", { stock_qty: 0 }))).toBe(true);
    expect(cartLineUnavailable(line("a"), dish("a"))).toBe(false);
  });

  it("flags a dead selected variant and two absolutes, passes live variant", () => {
    const live = dish("tee", {
      option_groups: [{ id: 1, options: [
        { id: 11, name: "M", price_delta: 0, stock_qty: 0 },
        { id: 12, name: "L", price_delta: 0, stock_qty: 3 },
        { id: 13, name: "XL", price_delta: 0, price_absolute: 80 },
        { id: 14, name: "XXL", price_delta: 0, price_absolute: 90 },
      ] }],
    });
    expect(cartLineUnavailable(line("tee", { options: [{ id: 11 }] }), live)).toBe(true);
    expect(cartLineUnavailable(
      line("tee", { options: [{ id: 13 }, { id: 14 }] }), live)).toBe(true);
    expect(cartLineUnavailable(line("tee", { options: [{ id: 12 }] }), live)).toBe(false);
    expect(cartLineUnavailable(line("tee"), live)).toBe(false);
  });

  it("marketplace page guard uses the shared truth", () => {
    const page = src("../../pages/MarketplaceMenuPage.vue");
    expect(page).toContain("cartLineUnavailable(item, live)");
    expect(page).not.toContain(
      "live.is_available === false || live.combo_unavailable === true || live.is_schedule_available === false");
  });
});

describe("Heavy55c closed shop vocab", () => {
  it("shops reuse neutral closed copy, restaurant keeps its key", () => {
    for (const bt of ["retail", "grocery", "bakery", "pharmacy", "other", "clothing"]) {
      expect(currentlyClosedLabelKey(bt, "cartPage.restaurantCurrentlyClosed"))
        .toBe("dishPage.restaurantCurrentlyClosed");
    }
    for (const bt of ["restaurant", "cafe", "", null, undefined]) {
      expect(currentlyClosedLabelKey(bt, "cartPage.restaurantCurrentlyClosed"))
        .toBe("cartPage.restaurantCurrentlyClosed");
    }
  });

  it("cart/category/dish closed surfaces follow business type", () => {
    for (const rel of ["../../pages/Cart.vue", "../../pages/CategoryPage.vue",
                       "../../pages/DishPage.vue"]) {
      const page = src(rel);
      expect(page).toContain("currentlyClosedLabelKey(tenant.businessType");
      expect(page).not.toContain("t('cartPage.restaurantCurrentlyClosed')");
      expect(page).not.toContain('t("cartPage.restaurantCurrentlyClosed")');
    }
  });
});
