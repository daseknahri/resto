import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { estimateWeightLine, galleryImages, snapWeightQty } from "../shopCatalog.js";

const read = (rel) => readFileSync(new URL(rel, import.meta.url), "utf8");

describe("Heavy24c shop", () => {
  it("gallery drops script/data URLs from legacy rows", () => {
    expect(galleryImages({
      image_url: "javascript:alert(1)",
      gallery_urls: ["data:image/svg+xml,x", "https://x.test/a.jpg", "/media/b.jpg"],
    })).toEqual(["https://x.test/a.jpg", "/media/b.jpg"]);
  });

  it("snap never returns a qty below a step multiple (legacy min)", () => {
    // Legacy row: min 0.3 with step 0.25 — backend refuses 0.3, so the
    // first sellable qty is 0.5, not the raw minimum.
    expect(snapWeightQty({ unit_step: "0.250", min_qty: "0.300" }, 0.1)).toBe(0.5);
    expect(snapWeightQty({ unit_step: "0.500", min_qty: "0.250" }, 0.1)).toBe(0.5);
  });

  it("weight estimate invalid tolerance falls back to 10, never NaN/negative", () => {
    expect(estimateWeightLine(40, 1.5, "abc").tolerancePct).toBe(10);
    expect(estimateWeightLine(-40, -1.5, 10).estimated).toBe(0);
  });

  it("DishCard card+compact layouts carry shop badges like row", () => {
    const src = read("../../components/DishCard.vue");
    // perKg/quote/photos appear in all three layouts, not row only.
    expect(src.split("menu.perKg").length - 1).toBeGreaterThanOrEqual(3);
    // Heavy29 C: quote/on-request badge renamed priceOnRequest.
    expect(src.split("menu.priceOnRequest").length - 1).toBeGreaterThanOrEqual(3);
    expect(src.split("menu.photos").length - 1).toBeGreaterThanOrEqual(3);
  });

  it("DishPage gates quote/service out of cart and disables dead variants", () => {
    const src = read("../../pages/DishPage.vue");
    expect(src).toContain("isQuoteMode");
    expect(src).toContain("variantAvailable");
    expect(src).toContain("menu.quoteRequest");
    expect(src).toContain("menu.perKg");
  });

  it("StepDishes gallery does not silently drop the 9th photo", () => {
    const src = read("../../onboarding/StepDishes.vue");
    expect(src).not.toContain(".filter(Boolean).slice(0, 8)");
  });

  it("catalogue search finds SKU/barcode (onboarding hint truth)", () => {
    for (const rel of ["../../pages/Menu.vue", "../../pages/MarketplaceMenuPage.vue"]) {
      const src = read(rel);
      expect(src, rel).toContain("attributes?.sku");
      expect(src, rel).toContain("attributes?.barcode");
    }
  });
});
