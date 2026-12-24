// Heavy35 C Magic Stic R1 pilot walk (24 Dec 2026).
// Blockers proven red first on heavy34 9a4be06c:
// - The cart store dropped pack_min_qty/pack_step_qty on normalize, so
//   the Cart stepper moved pack lines by 1 (below the B2B pack floor,
//   off-step) and merge clamped at 99 (off-step for pack 12) although
//   checkout refuses those quantities.
// - Quote / price-on-request lines had no cart representation at all:
//   every entry point toasted "quote request" and added nothing, so
//   the on-request DEMO hygiene catalogue could never reach the
//   WhatsApp handoff that already supports quote lines.
import { beforeEach, describe, expect, it } from "vitest";
import { createPinia, setActivePinia } from "pinia";
import { isQuoteLine, quoteLineFields } from "../shopCatalog";
import { useCartStore } from "../../stores/cart";

const packDish = {
  slug: "demo-cleaner", name: "DEMO All-purpose cleaner 1L",
  price: null, currency: "MAD", price_visibility: "on_request",
  selling_mode: "piece", pack_min_qty: 12, pack_step_qty: 12,
};

describe("Heavy35c Magic R1 cart", () => {
  beforeEach(() => {
    localStorage.clear();
    setActivePinia(createPinia());
  });

  it("quote line fields mark the line request-only with pack rules", () => {
    expect(quoteLineFields(packDish)).toEqual({
      price: 0, price_visibility: "on_request", selling_mode: "piece",
      pack_min_qty: 12, pack_step_qty: 12,
    });
    expect(quoteLineFields({ slug: "x", price: 10 })).toBeNull();
    expect(isQuoteLine({ price_visibility: "on_request" })).toBe(true);
    expect(isQuoteLine({ selling_mode: "quote" })).toBe(true);
    expect(isQuoteLine({ selling_mode: "service" })).toBe(true);
    expect(isQuoteLine({ selling_mode: "piece" })).toBe(false);
  });

  it("pack quote line keeps knobs, steps by pack, never totals", () => {
    const cart = useCartStore();
    cart.add({
      key: "demo-cleaner::", slug: packDish.slug, name: packDish.name,
      currency: "MAD", qty: 12, note: "", option_ids: [],
      option_labels: [], ...quoteLineFields(packDish),
    });
    const line = cart.items[0];
    expect(line.pack_min_qty).toBe(12);
    expect(line.pack_step_qty).toBe(12);
    expect(line.price).toBe(0);
    expect(cart.total).toBe(0);
    cart.increment(line.key);
    expect(cart.items[0].qty).toBe(24);
    cart.decrement(line.key);
    expect(cart.items[0].qty).toBe(12);
    cart.decrement(line.key); // at pack floor: remove, never 11
    expect(cart.items).toHaveLength(0);
  });

  it("pack merge caps on-step at 999, never clamps to 99", () => {
    const cart = useCartStore();
    const add = (qty) => cart.add({
      key: "demo-soap::", slug: "demo-soap", name: "DEMO Dish soap",
      price: 10, currency: "MAD", qty, note: "", option_ids: [],
      option_labels: [], pack_min_qty: 12, pack_step_qty: 12,
    });
    add(96);
    add(12);
    expect(cart.items[0].qty).toBe(108);
    add(996);
    expect(cart.items[0].qty).toBe(996); // largest pack-12 qty <= 999
    expect(cart.total).toBe(9960);
  });

  it("stored quote pack line survives reload normalize", () => {
    const cart = useCartStore();
    cart.add({
      key: "demo-cleaner::", slug: packDish.slug, name: packDish.name,
      currency: "MAD", qty: 12, note: "", option_ids: [],
      option_labels: [], ...quoteLineFields(packDish),
    });
    setActivePinia(createPinia());
    const reloaded = useCartStore();
    expect(reloaded.items[0].pack_step_qty).toBe(12);
    expect(isQuoteLine(reloaded.items[0])).toBe(true);
    expect(reloaded.total).toBe(0);
  });
});
