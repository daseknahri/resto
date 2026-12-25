/**
 * Heavy54 C store.
 * - Marketplace reorder seeded combo-unavailable / schedule-closed
 *   / quote / on-request / stock-dead lines checkout refuses, priced
 *   an absolute variant as base+delta, and kept off-step pack qty.
 * - Order-status pay-wallet error read "call the restaurant" for
 *   shops (walletUnavailableLabelKey missed this surface).
 */
import { describe, it, expect } from "vitest";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, resolve } from "node:path";
import { resolveMarketplaceReorderItems } from "../reorder";

const here = dirname(fileURLToPath(import.meta.url));
const src = (rel) => readFileSync(resolve(here, rel), "utf8");
const mapOf = (dishes) => new Map(dishes.map((d) => [d.slug, d]));
const item = (slug, extra = {}) => ({ slug, price: 10, qty: 1, ...extra });
const dish = (slug, extra = {}) => ({
  slug, name: slug, price: 10, is_available: true, ...extra,
});

describe("Heavy54c marketplace reorder truth", () => {
  it("drops lines checkout would refuse", () => {
    const dishes = [
      dish("combo", { combo_unavailable: true }),
      dish("sched", { is_schedule_available: false }),
      dish("quote", { selling_mode: "quote", price: null }),
      dish("service", { selling_mode: "service", price: null }),
      dish("onreq", { price_visibility: "on_request", price: null }),
      dish("stock0", { stock_qty: 0 }),
      dish("ok"),
    ];
    const { cart, dropped } = resolveMarketplaceReorderItems(
      dishes.map((d) => item(d.slug)), mapOf(dishes));
    expect(cart.map((l) => l.slug)).toEqual(["ok"]);
    expect(dropped).toBe(true);
  });

  it("drops a dead selected variant, prices absolute variant", () => {
    const dead = dish("dead", {
      option_groups: [{ id: 1, options: [
        { id: 11, name: "M", price_delta: 0, stock_qty: 0 }] }],
    });
    const abs = dish("abs", {
      price: 50,
      option_groups: [{ id: 1, options: [
        { id: 21, name: "XL", price_delta: 0, price_absolute: 80 },
        { id: 22, name: "Extra", price_delta: 5 }] }],
    });
    const { cart } = resolveMarketplaceReorderItems([
      item("dead", { options: [{ id: 11 }] }),
      item("abs", { price: 85, options: [{ id: 21 }, { id: 22 }] }),
    ], mapOf([dead, abs]));
    expect(cart.map((l) => l.slug)).toEqual(["abs"]);
    expect(cart[0].unitPrice).toBe(85);
  });

  it("snaps pack qty to min/step", () => {
    const pack = dish("pack", { pack_min_qty: 12, pack_step_qty: 12 });
    const { cart } = resolveMarketplaceReorderItems(
      [item("pack", { qty: 1 })], mapOf([pack]));
    expect(cart[0].qty).toBe(12);
  });
});

describe("Heavy54c order-status wallet vocab", () => {
  it("pay-wallet error follows business type", () => {
    const page = src("../../pages/OrderStatus.vue");
    expect(page).toContain(
      "walletUnavailableLabelKey(orderData.value?.business_type");
    expect(page).not.toContain('t("cartPage.walletUnavailable")');
  });
});
