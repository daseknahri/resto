// Heavy29 C shop / Magic Stic R1 proof tests (23 Dec 2026).
// Absolute variant price, pack min/step snapping, price on-request
// request-only, demo badge data, variant brand/unit search.
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import {
  dishMatchesSearch,
  isPriceOnRequest,
  optionDisplayPrice,
  packLineFields,
  snapPackQty,
  stepLineQty,
  variantHasData,
  variantUnitPrice,
} from "../shopCatalog";

const here = dirname(fileURLToPath(import.meta.url));
const read = (rel) => readFileSync(resolve(here, rel), "utf8");
const packDish = { slug: "cleaner", selling_mode: "piece",
  pack_min_qty: 12, pack_step_qty: 6, price: "10.00" };

describe("Heavy29c shop helpers", () => {
  it("absolute variant price replaces base, delta adds", () => {
    expect(variantUnitPrice(40, [{ price_absolute: "95.00" },
      { price_delta: "5.00" }])).toBe(100);
    expect(variantUnitPrice(40, [{ price_delta: "8.00" }])).toBe(48);
    expect(variantUnitPrice(40, [])).toBe(40);
    expect(optionDisplayPrice({ price_absolute: "95.00" }))
      .toEqual({ amount: 95, absolute: true });
    expect(optionDisplayPrice({ price_delta: "5.00" }))
      .toEqual({ amount: 5, absolute: false });
  });

  it("pack qty snaps to min/step and cart steps by pack", () => {
    expect(snapPackQty(packDish, 1)).toBe(12);
    expect(snapPackQty(packDish, 13)).toBe(12);
    expect(snapPackQty(packDish, 16)).toBe(18);
    expect(packLineFields(packDish))
      .toEqual({ qty: 12, pack_min_qty: 12, pack_step_qty: 6 });
    expect(packLineFields({ selling_mode: "piece" })).toBeNull();
    const line = { qty: 12, pack_min_qty: 12, pack_step_qty: 6 };
    expect(stepLineQty(line, 1)).toEqual({ qty: 18, qty_decimal: null });
    expect(stepLineQty(line, -1)).toBeNull();
    expect(stepLineQty({ qty: 18, pack_min_qty: 12, pack_step_qty: 6 }, -1))
      .toEqual({ qty: 12, qty_decimal: null });
  });

  it("price on-request and demo flags", () => {
    expect(isPriceOnRequest({ price_visibility: "on_request" })).toBe(true);
    expect(isPriceOnRequest({ price_visibility: "public" })).toBe(false);
    expect(isPriceOnRequest({})).toBe(false);
  });

  it("variant brand/unit/absolute rows are data and searchable", () => {
    expect(variantHasData({ price_absolute: "95.00" })).toBe(true);
    expect(variantHasData({ brand: "Acme" })).toBe(true);
    expect(variantHasData({ unit_label: "carton x12" })).toBe(true);
    const dish = { name: "Cleaner", attributes: {},
      options: [{ name: "1L", brand: "Acme", unit_label: "carton x12" }] };
    expect(dishMatchesSearch(dish, "acme")).toBe(true);
    expect(dishMatchesSearch(dish, "carton")).toBe(true);
  });
});

describe("Heavy29c wiring", () => {
  it("QuickAddSheet prices absolute variants and refuses on-request", () => {
    const src = read("../../components/QuickAddSheet.vue");
    expect(src).toContain("variantUnitPrice");
    expect(src).toContain("isPriceOnRequest");
    expect(src).toContain("packLineFields");
  });

  it("DishCard shows demo + on-request, seeds pack qty", () => {
    const src = read("../../components/DishCard.vue");
    expect(src).toContain("is_demo");
    expect(src).toContain("isPriceOnRequest");
    expect(src).toContain("packLineFields");
  });

  it("StepDishes edits R1 fields and can clear demo catalogue", () => {
    const src = read("../../onboarding/StepDishes.vue");
    expect(src).toContain("price_visibility");
    expect(src).toContain("pack_step_qty");
    expect(src).toContain("stock_on_confirmation");
    expect(src).toContain("price_absolute");
    expect(src).toContain("demo-catalogue/clear");
  });

  it("i18n carries R1 keys in en/fr/ar", () => {
    for (const lang of ["en", "fr", "ar"]) {
      const src = read(`../../i18n/messages-${lang}.js`);
      expect(src).toContain("priceOnRequest");
      expect(src).toContain("demoBadge");
    }
  });
});
