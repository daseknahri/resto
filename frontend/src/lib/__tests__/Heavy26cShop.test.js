import { readFileSync } from "node:fs";
import { describe, expect, it, beforeEach, vi } from "vitest";
import { mount } from "@vue/test-utils";
import { setActivePinia, createPinia } from "pinia";

vi.mock("../../composables/useI18n", () => ({
  useI18n: () => ({ t: (k) => k, formatPrice: (v) => `$${Number(v).toFixed(2)}` }),
}));

import QuickAddSheet from "../../components/QuickAddSheet.vue";
import { useCartStore } from "../../stores/cart";
import {
  appendGalleryUrls,
  firstAvailableOption,
  formatWeightQty,
  nextWeightQty,
} from "../shopCatalog.js";

const read = (rel) => readFileSync(new URL(rel, import.meta.url), "utf8");

const DEAD_FIRST_DISH = {
  slug: "dates",
  name: "Dates",
  price: 40,
  currency: "MAD",
  selling_mode: "weight",
  unit_step: "0.250",
  min_qty: "0.500",
  options: [
    { id: 31, name: "Gift box", price_delta: 5, is_required: true, stock_qty: 0 },
    { id: 32, name: "Bag", price_delta: 0, is_required: false },
  ],
  option_groups: [
    {
      id: 1, name: "Pack", min_select: 1, max_select: 1,
      options: [
        { id: 11, name: "Sold out pack", price_delta: 0, is_available: false },
        { id: 12, name: "Standard", price_delta: 0 },
      ],
    },
  ],
};

describe("Heavy26c shop", () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    localStorage.clear();
  });

  it("QuickAddSheet disables dead variants and preselects first available", async () => {
    const cart = useCartStore();
    const w = mount(QuickAddSheet, { props: { dish: DEAD_FIRST_DISH, currency: "MAD" } });
    const inputs = w.findAll("input[type='radio'], input[type='checkbox']");
    const dead = inputs.filter((i) => i.attributes("disabled") !== undefined);
    expect(dead.length).toBeGreaterThanOrEqual(2);
    await w.find("button.ui-btn-primary").trigger("click");
    expect(cart.items).toHaveLength(1);
    // Dead required flat (31) and dead group first (11) never ride the line.
    expect(cart.items[0].option_ids).toEqual([12]);
  });

  it("QuickAddSheet weight picker steps by unit_step from min_qty", async () => {
    const cart = useCartStore();
    const w = mount(QuickAddSheet, { props: { dish: DEAD_FIRST_DISH, currency: "MAD" } });
    expect(w.text()).toContain("0.5");
    const buttons = w.findAll("button");
    const plus = buttons.find((b) => b.attributes("aria-label") === "dishPage.increaseQuantity");
    await plus.trigger("click");
    expect(w.text()).toContain("0.75");
    await w.find("button.ui-btn-primary").trigger("click");
    expect(cart.items[0].qty).toBe(1);
    expect(cart.items[0].qty_decimal).toBe(0.75);
    expect(cart.items[0].selling_mode).toBe("weight");
    expect(cart.total).toBeCloseTo(30, 2);
  });

  it("cart store merges weight lines by kg and steps decrement to removal", () => {
    const cart = useCartStore();
    const line = {
      key: "dates::", slug: "dates", name: "Dates", price: 40, qty: 1,
      selling_mode: "weight", qty_decimal: 0.5, unit_step: 0.25, min_qty: 0.5,
    };
    cart.add(line);
    cart.add({ ...line, qty_decimal: 0.25 });
    expect(cart.items).toHaveLength(1);
    expect(cart.items[0].qty_decimal).toBe(0.75);
    expect(cart.total).toBeCloseTo(30, 2);
    expect(cart.count).toBe(1);
    cart.decrement("dates::");
    expect(cart.items[0].qty_decimal).toBe(0.5);
    cart.decrement("dates::");
    expect(cart.items).toHaveLength(0);
  });

  it("shopCatalog weight/gallery helpers", () => {
    expect(nextWeightQty(DEAD_FIRST_DISH, 0.5, 1)).toBe(0.75);
    expect(nextWeightQty(DEAD_FIRST_DISH, 0.5, -1)).toBe(0.5);
    expect(formatWeightQty(0.5)).toBe("0.5");
    expect(formatWeightQty(1.25)).toBe("1.25");
    expect(firstAvailableOption(DEAD_FIRST_DISH.option_groups[0].options).id).toBe(12);
    expect(appendGalleryUrls(["/media/a.jpg"], ["/media/a.jpg", "/media/b.jpg"]))
      .toEqual(["/media/a.jpg", "/media/b.jpg"]);
    expect(appendGalleryUrls(
      Array.from({ length: 8 }, (_, i) => `/media/${i}.jpg`),
      ["/media/new.jpg"],
    )).toHaveLength(8);
  });

  it("DishPage gallery carousel + weight picker + available preselect", () => {
    const src = read("../../pages/DishPage.vue");
    expect(src).toContain("variantGalleryImages(dish"); // heavy39-C: variant photo leads gallery (pin flip, integrator)
    expect(src).toContain("selectedGalleryIndex");
    expect(src).toContain("qty_decimal");
    expect(src).toContain("firstAvailableOption");
  });

  it("Cart payload carries qty_decimal and weight lines stay editable", () => {
    const src = read("../../pages/Cart.vue");
    expect(src).toContain("qty_decimal: item.qty_decimal");
    expect(src).toContain("initial-qty-decimal");
  });

  it("StepDishes gallery upload appends instead of URL-only", () => {
    const src = read("../../onboarding/StepDishes.vue");
    expect(src).toContain("uploadGalleryImages");
    expect(src).toContain("appendGalleryUrls");
  });
});
