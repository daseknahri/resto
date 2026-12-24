// Heavy36 C store/physical-products residuals (24 Dec 2026), base
// heavy35-integrate 6bccd7e4. Store-A clothing (eb3b2733) and store-B
// pharmacy (54e88d9b) heads are NOT in base; these are their named
// residuals that do not duplicate their fixes:
// - Cart line thumbnail: cart normalize dropped image_url and no add
//   site passed it, so clothing/pharmacy carts were text-only rows.
// - Marketplace sold-out parity: isDishOrderable ignored dish stock
//   and dead required variants, so an all-sold-out product read
//   orderable on the marketplace until checkout refused.
// - Pharmacy owner UI: no expiry/lot/age/medicine-flag fields in the
//   dish editor (store-B residual 4).
import { readFileSync } from "node:fs";
import { beforeEach, describe, expect, it } from "vitest";
import { createPinia, setActivePinia } from "pinia";
import { dishSoldOutByStock } from "../shopCatalog";
import { useCartStore } from "../../stores/cart";

const src = (rel) => readFileSync(new URL(rel, import.meta.url), "utf8");

describe("Heavy36c cart thumbnail", () => {
  beforeEach(() => {
    localStorage.clear();
    setActivePinia(createPinia());
  });

  it("keeps a safe image_url through add + persist + reload", () => {
    const cart = useCartStore();
    cart.add({
      key: "tee::", slug: "tee", name: "Tee", price: 99, qty: 1,
      currency: "MAD", image_url: "https://cdn.example/tee.jpg",
      note: "", option_ids: [], option_labels: [],
    });
    expect(cart.items[0].image_url).toBe("https://cdn.example/tee.jpg");
    setActivePinia(createPinia());
    const reloaded = useCartStore();
    expect(reloaded.items[0].image_url).toBe("https://cdn.example/tee.jpg");
  });

  it("drops unsafe image URLs at normalize", () => {
    const cart = useCartStore();
    for (const bad of ["javascript:alert(1)", "data:image/png;base64,x",
      'https://x/y.jpg" onerror="1', "https://x/a b.jpg"]) {
      cart.clear?.();
      cart.items = [];
      cart.add({
        key: "tee::", slug: "tee", name: "Tee", price: 99, qty: 1,
        currency: "MAD", image_url: bad, note: "", option_ids: [],
        option_labels: [],
      });
      expect(cart.items[0].image_url || "").toBe("");
    }
  });

  it("add sites pass image_url and cart rows render it", () => {
    for (const rel of [
      "../../components/DishCard.vue",
      "../../components/QuickAddSheet.vue",
      "../../pages/CategoryPage.vue",
      "../../pages/DishPage.vue",
      "../../pages/MarketplaceMenuPage.vue",
    ]) {
      expect(src(rel), rel).toContain("image_url:");
    }
    expect(src("../../components/CartLineItem.vue")).toContain("item.image_url");
    expect(src("../../components/MarketplaceCheckoutCartItems.vue"))
      .toContain("item.image_url");
  });
});

describe("Heavy36c marketplace sold-out parity", () => {
  const live = { id: 1, is_available: true, stock_qty: 3 };
  const dead = { id: 2, is_available: true, stock_qty: 0 };

  it("dish stock 0 / garbage reads sold out, untracked does not", () => {
    expect(dishSoldOutByStock({ stock_qty: 0 })).toBe(true);
    expect(dishSoldOutByStock({ stock_qty: "abc" })).toBe(true);
    expect(dishSoldOutByStock({ stock_qty: null })).toBe(false);
    expect(dishSoldOutByStock({ stock_qty: 5 })).toBe(false);
    expect(dishSoldOutByStock({})).toBe(false);
  });

  it("required group with no live variant reads sold out", () => {
    expect(dishSoldOutByStock({
      option_groups: [{ min_select: 1, options: [dead] }],
    })).toBe(true);
    expect(dishSoldOutByStock({
      option_groups: [{ min_select: 1, options: [dead, live] }],
    })).toBe(false);
    // Optional groups never block the product.
    expect(dishSoldOutByStock({
      option_groups: [{ min_select: 0, options: [dead] }],
    })).toBe(false);
  });

  it("dead required flat variant reads sold out", () => {
    expect(dishSoldOutByStock({
      options: [{ ...dead, is_required: true }],
    })).toBe(true);
    expect(dishSoldOutByStock({
      options: [{ ...dead, is_required: false }],
    })).toBe(false);
  });

  it("marketplace orderable check uses the stock truth", () => {
    expect(src("../../pages/MarketplaceMenuPage.vue"))
      .toContain("dishSoldOutByStock");
  });
});

describe("Heavy36c pharmacy owner fields", () => {
  it("dish editor exposes expiry/lot/age/medicine-flag inputs", () => {
    const step = src("../../onboarding/StepDishes.vue");
    for (const key of ["expiry_date", "lot_number", "min_age",
      "prescription_only", "regulated_medicine"]) {
      expect(step, key).toContain(`attributes.${key}`);
    }
  });
});
