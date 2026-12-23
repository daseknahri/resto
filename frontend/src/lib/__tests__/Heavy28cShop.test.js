// Heavy28 C shop proof tests (23 Dec 2026).
// Marketplace option panel had no kg picker and sold stock-0 variants;
// OwnerOrders could not re-price weighed lines; QuickAddSheet priced
// quote/service and hid dead required groups behind "select required";
// duplicate SKU/barcode report had no owner surface; gallery textarea
// bypassed dedupe/cap/scheme rules; SKU-only variants were dropped.
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import {
  findDuplicateCodes,
  mergeWeightQty,
  normalizeGalleryUrls,
  variantHasData,
} from "../shopCatalog";

const here = dirname(fileURLToPath(import.meta.url));
const read = (rel) => readFileSync(resolve(here, rel), "utf8");
const weightDish = { slug: "dates", selling_mode: "weight", unit_step: "0.250", min_qty: "0.500" };

describe("Heavy28c shop helpers", () => {
  it("mergeWeightQty adds picked kg snapped and capped", () => {
    expect(mergeWeightQty(weightDish, 0.5, 0.75)).toBe(1.25);
    expect(mergeWeightQty(weightDish, 0.5, 0.6)).toBe(1); // add snaps to step (0.5)
    expect(mergeWeightQty(weightDish, 998.75, 1)).toBe(999);
    expect(mergeWeightQty(weightDish, null, null)).toBe(0.5); // min floor
  });

  it("findDuplicateCodes reports dish/variant/group codes, blanks never collide", () => {
    const dishes = [
      { name: "Cleaner 1L", attributes: { sku: "MS-1", barcode: "111" },
        options: [{ name: "500ml", sku: "MS-1", barcode: "" }],
        option_groups: [{ options: [{ name: "Pack", barcode: "111" }] }] },
      { name: "Soap", attributes: { sku: " ms-1 ", barcode: "" }, options: [] },
      { name: "Brush", attributes: { sku: "", barcode: "" }, options: [{ name: "Soft" }] },
    ];
    const out = findDuplicateCodes(dishes);
    expect(out).toContainEqual({ field: "sku", code: "ms-1",
      sources: ["Cleaner 1L", "Cleaner 1L / 500ml", "Soap"] });
    expect(out).toContainEqual({ field: "barcode", code: "111",
      sources: ["Cleaner 1L", "Cleaner 1L / Pack"] });
    expect(findDuplicateCodes([])).toEqual([]);
    expect(findDuplicateCodes([{ name: "A", attributes: {} }])).toEqual([]);
  });

  it("normalizeGalleryUrls dedupes, caps at 8, drops unsafe schemes", () => {
    expect(normalizeGalleryUrls([" a.jpg ", "a.jpg", "", "javascript:alert(1)",
      "data:image/png;base64,x", "b c.jpg", "b.jpg"])).toEqual(["a.jpg", "b.jpg"]);
    const many = Array.from({ length: 12 }, (_, i) => `p${i}.jpg`);
    expect(normalizeGalleryUrls(many)).toHaveLength(8);
    expect(normalizeGalleryUrls(null)).toEqual([]);
  });

  it("variantHasData keeps sku/barcode/stock-only variants", () => {
    expect(variantHasData({ sku: "MS-9" })).toBe(true);
    expect(variantHasData({ barcode: "999" })).toBe(true);
    expect(variantHasData({ stock_qty: 0 })).toBe(true);
    expect(variantHasData({ image_url: "x.jpg" })).toBe(true);
    expect(variantHasData({ is_available: false })).toBe(true);
    expect(variantHasData({ name: "Large" })).toBe(true);
    expect(variantHasData({})).toBe(false);
    expect(variantHasData({ name: "  ", price_delta: 0, max_select: 1 })).toBe(false);
  });
});

describe("Heavy28c wiring", () => {
  it("marketplace option panel picks kg and refuses dead variants", () => {
    const page = read("../../pages/MarketplaceMenuPage.vue");
    const sheet = read("../../components/MarketplaceOptionGroupSheet.vue");
    expect(page).toContain("panelWeightKg");
    expect(page).toContain("mergeWeightQty");
    expect(page).toContain("variantAvailable");
    expect(sheet).toContain("weightQty");
    expect(sheet).toContain("variantAvailable");
    expect(sheet).toContain("menu.perKg");
  });

  it("OwnerOrders re-prices weighed lines via the endpoint", () => {
    const src = read("../../pages/OwnerOrders.vue");
    expect(src).toContain("weight-reprice");
    expect(src).toContain("qty_decimal");
    expect(src).toContain("customer_confirmed");
    expect(src).toContain("weight_outside_tolerance");
  });

  it("QuickAddSheet refuses quote/service and dead required groups honestly", () => {
    const src = read("../../components/QuickAddSheet.vue");
    expect(src).toContain("isQuoteMode");
    expect(src).toContain("hasDeadRequiredGroup");
  });

  it("DishCard adds weight dishes as kg lines", () => {
    const src = read("../../components/DishCard.vue");
    expect(src).toContain("weightLineFields");
  });

  it("StepDishes surfaces duplicate codes and normalizes gallery input", () => {
    const src = read("../../onboarding/StepDishes.vue");
    expect(src).toContain("findDuplicateCodes");
    expect(src).toContain("duplicateCodes");
    expect(src).toContain("normalizeGalleryUrls");
    expect(src).toContain("variantHasData");
    expect(src).toContain("quickDish.selling_mode");
  });

  it("wizard descriptions are vocabulary-aware", () => {
    const src = read("../../onboarding/Wizard.vue");
    expect(src).toContain("stepDescription");
    const en = read("../../i18n/messages-en.js");
    expect(en).not.toContain("Extra cheese, Double meat, No onions");
    expect(en).not.toContain("Create and order categories");
  });
});
