// Heavy33 C shop/other-business fresh-gap proof tests (24 Dec 2026).
// Weight qty cap landed off-step / above the backend 999 kg max
// (checkout-refused), fractional pack knobs snapped to fractional
// piece qtys, a garbage absolute variant price priced the line at 0
// (free), negative totals displayed, legacy non-array gallery/search
// payloads spread into chars or crashed, control-char gallery URLs
// saved-then-400 (backend refuses ord<32/127).
import { describe, expect, it } from "vitest";
import {
  appendGalleryUrls,
  dishMatchesSearch,
  galleryImages,
  mergeWeightQty,
  moveGalleryUrl,
  nextWeightQty,
  normalizeGalleryUrls,
  optionDisplayPrice,
  snapPackQty,
  snapWeightQty,
  stepLineQty,
  variantUnitPrice,
} from "../shopCatalog";

describe("Heavy33c shop catalogue guards", () => {
  it("weight qty never exceeds 999 and stays on-step at the cap", () => {
    const dish = { selling_mode: "weight", unit_step: "0.4", min_qty: "0.4" };
    // 999 is not a multiple of 0.4; largest on-step qty <= 999 is 998.8.
    expect(snapWeightQty(dish, 5000)).toBe(998.8);
    expect(nextWeightQty(dish, 998.8, 1)).toBe(998.8);
    expect(mergeWeightQty(dish, 900, 900)).toBe(998.8);
    expect(stepLineQty(
      { qty: 1, qty_decimal: 998.8, unit_step: 0.4, min_qty: 0.4 }, 1,
    )).toEqual({ qty: 1, qty_decimal: 998.8 });
  });

  it("fractional pack knobs never snap to a fractional piece qty", () => {
    const dish = { pack_step_qty: 2.5, pack_min_qty: 2.5 };
    expect(Number.isInteger(snapPackQty(dish, 7))).toBe(true);
    const stepped = stepLineQty(
      { qty: 5, pack_step_qty: 2.5, pack_min_qty: 2.5 }, 1);
    expect(Number.isInteger(stepped.qty)).toBe(true);
  });

  it("garbage absolute price never prices the line at zero", () => {
    expect(variantUnitPrice(40, [{ price_absolute: "abc" }])).toBe(40);
    expect(variantUnitPrice(40, [{ price_absolute: "95.00" },
      { price_delta: "5.00" }])).toBe(100);
    expect(optionDisplayPrice({ price_absolute: "abc", price_delta: "5" }))
      .toEqual({ amount: 5, absolute: false });
  });

  it("negative variant totals never display below zero", () => {
    expect(variantUnitPrice(10, [{ price_delta: "-25" }])).toBe(0);
    expect(variantUnitPrice(-5, [])).toBe(0);
  });

  it("legacy non-array payloads do not spread or crash", () => {
    expect(appendGalleryUrls("https://x.example/a.jpg",
      ["https://x.example/b.jpg"])).toEqual(["https://x.example/b.jpg"]);
    expect(moveGalleryUrl("abc", 0, 1)).toEqual([]);
    expect(dishMatchesSearch(
      { name: "Soap", options: {}, option_groups: "x" }, "soap")).toBe(true);
  });

  it("control-char gallery URLs are dropped like the backend refuses", () => {
    const bad = "https://x.example/a\u0001b.jpg";
    expect(galleryImages({ image_url: "", gallery_urls: [bad] })).toEqual([]);
    expect(normalizeGalleryUrls([bad])).toEqual([]);
  });
});
