/**
 * Heavy44 C store: reorder shop-line seeding + driver call vocab.
 * Reorder seeded weight lines as piece lines at the per-kg price and
 * pack lines off-step (resolver carried no selling_mode/knobs, cart
 * dropped qty_decimal); recent-orders dropped the same fields.
 * DriverPageActiveJob still read "Call restaurant" for shop jobs
 * (heavy43 residual; payload carries business_type).
 */
import { describe, it, expect, beforeEach, vi } from "vitest";
import { setActivePinia, createPinia } from "pinia";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, resolve } from "node:path";
import { useCartStore } from "../../stores/cart";

const here = dirname(fileURLToPath(import.meta.url));
const src = (rel) => readFileSync(resolve(here, rel), "utf8");
const makeApi = (data) => ({ post: vi.fn(async () => ({ data })) });

describe("Heavy44c reorder shop lines", () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    localStorage.clear();
  });

  it("weight reorder keeps kg qty and mode", async () => {
    const cart = useCartStore();
    const api = makeApi({
      items: [{
        slug: "olives", name: "Olives", available: true,
        current_price: "40.00", currency: "MAD",
        current_option_ids: [], current_option_ids_valid: true,
        selling_mode: "weight", unit_step: "0.250", min_qty: "0.250",
        pack_min_qty: null, pack_step_qty: null,
      }],
      any_unavailable: false, any_options_dropped: false,
    });
    const res = await cart.reorderFromOrder(
      [{ slug: "olives", name: "Olives", price: 40, qty: 1,
         qty_decimal: 0.5, selling_mode: "weight", option_ids: [] }],
      api,
    );
    expect(res.added).toBe(1);
    expect(cart.items[0].selling_mode).toBe("weight");
    expect(cart.items[0].qty_decimal).toBe(0.5);
    expect(cart.items[0].qty).toBe(1);
  });

  it("pack reorder snaps qty to pack min/step", async () => {
    const cart = useCartStore();
    const api = makeApi({
      items: [{
        slug: "cleaner", name: "Cleaner", available: true,
        current_price: "30.00", currency: "MAD",
        current_option_ids: [], current_option_ids_valid: true,
        selling_mode: "piece", unit_step: null, min_qty: null,
        pack_min_qty: 12, pack_step_qty: 6,
      }],
      any_unavailable: false, any_options_dropped: false,
    });
    const res = await cart.reorderFromOrder(
      [{ slug: "cleaner", name: "Cleaner", price: 30, qty: 6,
         option_ids: [] }],
      api,
    );
    expect(res.added).toBe(1);
    expect(cart.items[0].qty).toBe(12);
    expect(cart.items[0].pack_step_qty).toBe(6);
  });

  it("recent orders keep weight/pack line shape", () => {
    const cart = useCartStore();
    cart.pushRecentOrder({
      order_number: "ORD-1", total: 20, currency: "MAD",
      items: [{
        slug: "olives", name: "Olives", price: 40, qty: 1,
        qty_decimal: 0.5, selling_mode: "weight",
        unit_step: 0.25, min_qty: 0.25,
        pack_min_qty: null, pack_step_qty: null, option_ids: [],
      }],
    });
    const item = cart.recentOrders[0].items[0];
    expect(item.selling_mode).toBe("weight");
    expect(item.qty_decimal).toBe(0.5);
  });

  it("driver active job call label follows business type", () => {
    const job = src("../../components/DriverPageActiveJob.vue");
    expect(job).toContain("callLabelKey(job.business_type)");
    expect(job).not.toContain("t('driver.callRestaurant')");
  });
});
