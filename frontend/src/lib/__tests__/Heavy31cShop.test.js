// Heavy31 C shop/onboarding fresh-gap proof tests (24 Dec 2026).
// CategoryPage quote/weight/pack/absolute, Waiter + marketplace sheet
// absolute display/price, StepDishes quick grouped variant editor,
// OwnerOrders bulk stock-shortage override, duplicate-code identity.
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import { findDuplicateCodes } from "../shopCatalog";

const here = dirname(fileURLToPath(import.meta.url));
const read = (rel) => readFileSync(resolve(here, rel), "utf8");

describe("Heavy31c wiring", () => {
  it("findDuplicateCodes reports same-named rows sharing a code", () => {
    const out = findDuplicateCodes([
      { name: "Soap", attributes: {}, options: [{ name: "500ml", sku: "MS-9" }] },
      { name: "Soap", attributes: {}, options: [{ name: "500ml", sku: " ms-9 " }] },
    ]);
    expect(out).toEqual([
      { field: "sku", code: "ms-9", sources: ["Soap / 500ml", "Soap / 500ml"] },
    ]);
  });

  it("CategoryPage refuses quote/on-request, seeds weight/pack, prices absolute", () => {
    const src = read("../../pages/CategoryPage.vue");
    expect(src).toContain("isPriceOnRequest");
    expect(src).toContain("isQuoteMode");
    expect(src).toContain("weightLineFields");
    expect(src).toContain("packLineFields");
    expect(src).toContain("variantUnitPrice");
    expect(src).toContain("priceOnRequest");
  });

  it("WaiterNewOrder prices and displays absolute variants", () => {
    const src = read("../../components/WaiterNewOrder.vue");
    expect(src).toContain("variantUnitPrice");
    expect(src).toContain("optionDisplayPrice");
  });

  it("MarketplaceOptionGroupSheet displays absolute variant price", () => {
    const src = read("../../components/MarketplaceOptionGroupSheet.vue");
    expect(src).toContain("optionDisplayPrice");
  });

  it("StepDishes quick grouped variants edit sku/stock/absolute/brand/unit", () => {
    const src = read("../../onboarding/StepDishes.vue");
    expect(src).toContain('v-model.trim="opt.sku"');
    expect(src).toContain('v-model.number="opt.stock_qty"');
    expect(src).toContain('v-model.trim="opt.brand"');
    expect(src).toContain('v-model.trim="opt.unit_label"');
    // grouped validation sees sku-only rows + negative absolute price
    expect(src).toContain("variantHasData(opt)");
    expect(src).toContain('groupOptionFieldKey(group, opt, "price_absolute")');
    expect(src).toContain('optionFieldKey(option, "price_absolute")');
  });

  it("OwnerOrders bulk confirm offers stock-shortage override retry", () => {
    const src = read("../../pages/OwnerOrders.vue");
    expect(src).toContain("stock_shortage_order_ids");
    expect(src).toContain("stock_override: true");
  });
});
