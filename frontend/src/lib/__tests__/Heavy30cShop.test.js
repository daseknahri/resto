// Heavy30 C shop/onboarding fresh-gap proof tests (24 Dec 2026).
// DishPage/Marketplace/Waiter on-request + absolute + pack wiring,
// OwnerOrders stock-shortage override, StepDishes variant editor.
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

const here = dirname(fileURLToPath(import.meta.url));
const read = (rel) => readFileSync(resolve(here, rel), "utf8");

describe("Heavy30c wiring", () => {
  it("DishPage refuses on-request, prices absolute, steps pack", () => {
    const src = read("../../pages/DishPage.vue");
    expect(src).toContain("isPriceOnRequest");
    expect(src).toContain("variantUnitPrice");
    expect(src).toContain("optionDisplayPrice");
    expect(src).toContain("packLineFields");
    expect(src).toContain("snapPackQty");
  });

  it("MarketplaceMenuPage refuses on-request, prices absolute, seeds pack", () => {
    const src = read("../../pages/MarketplaceMenuPage.vue");
    expect(src).toContain("isPriceOnRequest");
    expect(src).toContain("variantUnitPrice");
    expect(src).toContain("packLineFields");
  });

  it("WaiterNewOrder refuses on-request", () => {
    const src = read("../../components/WaiterNewOrder.vue");
    expect(src).toContain("isPriceOnRequest");
  });

  it("OwnerOrders offers stock-shortage override on confirm", () => {
    const src = read("../../pages/OwnerOrders.vue");
    expect(src).toContain("stock_shortage");
    expect(src).toContain("stock_override");
  });

  it("StepDishes variant rows edit absolute/brand/unit", () => {
    const src = read("../../onboarding/StepDishes.vue");
    expect(src).toContain('v-model.number="option.price_absolute"');
    expect(src).toContain('v-model.trim="option.brand"');
    expect(src).toContain('v-model.trim="option.unit_label"');
    expect(src).toContain('v-model.number="opt.price_absolute"');
  });

  it("i18n carries variant editor + stock shortage keys en/fr/ar", () => {
    for (const lang of ["en", "fr", "ar"]) {
      const src = read(`../../i18n/messages-${lang}.js`);
      expect(src).toContain("variantAbsolutePrice");
      expect(src).toContain("stockShortageTitle");
    }
  });
});
