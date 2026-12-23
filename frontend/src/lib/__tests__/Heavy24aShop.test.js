import { describe, expect, it } from "vitest";
import {
  estimateWeightLine, galleryImages, isQuoteMode, isWeightMode,
  sellingModeOf, snapWeightQty, variantAvailable,
} from "../shopCatalog.js";

describe("Heavy24a shopCatalog", () => {
  it("selling modes fail closed to piece", () => {
    expect(sellingModeOf({})).toBe("piece");
    expect(sellingModeOf({ selling_mode: "bogus" })).toBe("piece");
    expect(isWeightMode({ selling_mode: "weight" })).toBe(true);
    expect(isQuoteMode({ selling_mode: "quote" })).toBe(true);
    expect(isQuoteMode({ selling_mode: "service" })).toBe(true);
    expect(isQuoteMode({ selling_mode: "piece" })).toBe(false);
  });
  it("gallery dedupes cover + extras", () => {
    expect(galleryImages({ image_url: "a.jpg", gallery_urls: ["a.jpg", "b.jpg", ""] }))
      .toEqual(["a.jpg", "b.jpg"]);
    expect(galleryImages({})).toEqual([]);
  });
  it("variant availability honours stock + flag", () => {
    expect(variantAvailable({ stock_qty: null })).toBe(true);
    expect(variantAvailable({ stock_qty: 0 })).toBe(false);
    expect(variantAvailable({ stock_qty: 5, is_available: false })).toBe(false);
  });
  it("weight estimate band mirrors backend", () => {
    expect(estimateWeightLine(40, 1.5, 10))
      .toEqual({ estimated: 60, low: 54, high: 66, tolerancePct: 10 });
  });
  it("weight qty snaps to step with minimum", () => {
    const dish = { unit_step: "0.250", min_qty: "0.500" };
    expect(snapWeightQty(dish, 1.1)).toBe(1);
    expect(snapWeightQty(dish, 0.1)).toBe(0.5);
    expect(snapWeightQty({}, 2)).toBe(2);
  });
});
