// Heavy27 C shop proof tests (23 Dec 2026).
// Marketplace cart + waiter/staff-append had no fractional-kg handling
// (weight sold whole pieces, quote addable), gallery had no reorder,
// variant barcode/image had no owner UI, code search missed variants.
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import {
  dishMatchesSearch,
  lineQtyAmount,
  moveGalleryUrl,
  stepLineQty,
  weightLineFields,
} from "../shopCatalog";

const here = dirname(fileURLToPath(import.meta.url));
const read = (rel) => readFileSync(resolve(here, rel), "utf8");

const weightDish = {
  slug: "dates", selling_mode: "weight",
  unit_step: "0.250", min_qty: "0.500",
};

describe("Heavy27c shop helpers", () => {
  it("weightLineFields seeds a kg line at the sellable minimum", () => {
    expect(weightLineFields(weightDish)).toEqual({
      selling_mode: "weight", qty: 1, qty_decimal: 0.5,
      unit_step: 0.25, min_qty: 0.5,
    });
    expect(weightLineFields({ selling_mode: "piece" })).toBeNull();
    expect(weightLineFields({ selling_mode: "quote" })).toBeNull();
  });

  it("stepLineQty steps kg by unit_step and removes at the minimum", () => {
    const line = { qty: 1, qty_decimal: 0.5, unit_step: 0.25, min_qty: 0.5 };
    expect(stepLineQty(line, 1)).toEqual({ qty: 1, qty_decimal: 0.75 });
    expect(stepLineQty({ ...line, qty_decimal: 0.75 }, -1))
      .toEqual({ qty: 1, qty_decimal: 0.5 });
    expect(stepLineQty(line, -1)).toBeNull();
    expect(stepLineQty({ qty: 2 }, 1)).toEqual({ qty: 3, qty_decimal: null });
    expect(stepLineQty({ qty: 1 }, -1)).toBeNull();
    // Heavy29 C: piece cap raised 99 -> 999 for pack quantities.
    expect(stepLineQty({ qty: 99 }, 1)).toEqual({ qty: 100, qty_decimal: null });
    expect(stepLineQty({ qty: 999 }, 1)).toEqual({ qty: 999, qty_decimal: null });
  });

  it("lineQtyAmount prefers kg over piece count", () => {
    expect(lineQtyAmount({ qty: 1, qty_decimal: 0.75 })).toBe(0.75);
    expect(lineQtyAmount({ qty: 3 })).toBe(3);
  });

  it("moveGalleryUrl reorders without mutating or wrapping", () => {
    const urls = ["a", "b", "c"];
    expect(moveGalleryUrl(urls, 0, 1)).toEqual(["b", "a", "c"]);
    expect(moveGalleryUrl(urls, 2, -1)).toEqual(["a", "c", "b"]);
    expect(moveGalleryUrl(urls, 0, -1)).toEqual(["a", "b", "c"]);
    expect(moveGalleryUrl(urls, 2, 1)).toEqual(["a", "b", "c"]);
    expect(urls).toEqual(["a", "b", "c"]);
  });

  it("dishMatchesSearch finds variant sku/barcode and dish codes", () => {
    const dish = {
      name: "Dates", description: "", slug: "dates",
      attributes: { sku: "D-1", barcode: "111", brand: "Sahara" },
      options: [{ sku: "D-500", barcode: "222" }],
      option_groups: [{ options: [{ sku: "D-1KG", barcode: "333" }] }],
    };
    for (const q of ["d-500", "222", "d-1kg", "333", "sahara", "dates"]) {
      expect(dishMatchesSearch(dish, q), q).toBe(true);
    }
    expect(dishMatchesSearch(dish, "nope")).toBe(false);
    expect(dishMatchesSearch(dish, "")).toBe(true);
  });
});

describe("Heavy27c wiring", () => {
  it("marketplace cart carries kg end to end and refuses quote", () => {
    const src = read("../../pages/MarketplaceMenuPage.vue");
    expect(src).toContain("weightLineFields");
    expect(src).toContain("qty_decimal");
    expect(src).toContain("isQuoteMode");
    const items = read("../../components/MarketplaceCheckoutCartItems.vue");
    expect(items).toContain("qty_decimal");
    expect(items).toContain("formatWeightQty");
  });

  it("waiter new-order/append carries kg, refuses quote, searches codes", () => {
    const src = read("../../components/WaiterNewOrder.vue");
    expect(src).toContain("weightLineFields");
    expect(src).toContain("qty_decimal");
    expect(src).toContain("isQuoteMode");
    expect(src).toContain("dishMatchesSearch");
  });

  it("StepDishes gallery reorder + variant barcode/image owner UI", () => {
    const src = read("../../onboarding/StepDishes.vue");
    expect(src).toContain("moveGalleryUrl");
    expect(src).toContain("option.barcode");
    expect(src).toContain("option.image_url");
    expect(src).toContain("dishMatchesSearch");
  });
});
