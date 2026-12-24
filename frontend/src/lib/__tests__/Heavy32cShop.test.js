// Heavy32 C shop/onboarding fresh-gap proof tests (24 Dec 2026).
// Marketplace quote price display, gallery string/unsafe lanes,
// variant garbage stock, pack cap off-step, search by unit,
// onboarding variant "" stock/absolute payload, grouped stock
// validation, clone variant stock reset.
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it, vi } from "vitest";
import {
  dishMatchesSearch, galleryImages, normalizeGalleryUrls,
  snapPackQty, stepLineQty, variantAvailable,
} from "../shopCatalog";

vi.mock("../api", () => ({
  default: {
    put: vi.fn(() => Promise.resolve({ data: {} })),
    get: vi.fn(() => Promise.resolve({ data: [] })),
    post: vi.fn(() => Promise.resolve({ data: { id: 101 } })),
  },
  extractApiErrorMessage: (err, fallback = "") => fallback,
  mapApiErrorCode: () => "",
}));
vi.mock("../slug", () => ({ slugify: (s) => String(s || "") }));
vi.mock("../staleCache", () => ({ bustCache: vi.fn() }));
vi.mock("../../i18n/translate", () => ({ translate: (k) => k }));

import api from "../api";
import { dishOptionApi } from "../onboardingApi";

const here = dirname(fileURLToPath(import.meta.url));
const read = (rel) => readFileSync(resolve(here, rel), "utf8");

describe("Heavy32c shopCatalog", () => {
  it("galleryImages does not spread a legacy string gallery", () => {
    expect(galleryImages({
      image_url: "/media/a.jpg",
      gallery_urls: "/media/b.jpg",
    })).toEqual(["/media/a.jpg"]);
    expect(normalizeGalleryUrls("/media/b.jpg")).toEqual([]);
  });

  it("galleryImages drops whitespace/quote/backslash URLs", () => {
    expect(galleryImages({
      image_url: "",
      gallery_urls: ["/media/a b.jpg", '/media/a".jpg',
        "/media\\a.jpg", "/media/ok.jpg"],
    })).toEqual(["/media/ok.jpg"]);
  });

  it("variantAvailable treats garbage stock as unavailable", () => {
    expect(variantAvailable({ stock_qty: "abc" })).toBe(false);
    expect(variantAvailable({ stock_qty: NaN })).toBe(false);
    expect(variantAvailable({ stock_qty: 3 })).toBe(true);
    expect(variantAvailable({ stock_qty: null })).toBe(true);
  });

  it("pack cap stays on-step", () => {
    const dish = { pack_min_qty: 12, pack_step_qty: 6 };
    expect(snapPackQty(dish, 5000) % 6).toBe(0);
    expect(snapPackQty(dish, 5000)).toBeLessThanOrEqual(999);
    const line = { qty: 996, pack_min_qty: 12, pack_step_qty: 6 };
    expect(stepLineQty(line, 1).qty % 6).toBe(0);
    expect(stepLineQty(line, 1).qty).toBeLessThanOrEqual(999);
  });

  it("search matches dish unit attribute", () => {
    expect(dishMatchesSearch(
      { name: "Cleaner", attributes: { unit: "carton x12" } },
      "carton")).toBe(true);
  });
});

describe("Heavy32c onboardingApi variant payload", () => {
  it("cleared stock/absolute send null, not empty string", async () => {
    await dishOptionApi.upsert({
      dish: 7, name: "500ml", price_delta: 0,
      stock_qty: "", price_absolute: "",
    });
    const sent = api.post.mock.calls.at(-1)[1];
    expect(sent.stock_qty).toBeNull();
    expect(sent.price_absolute).toBeNull();
  });
});

describe("Heavy32c wiring", () => {
  it("MarketplaceMenuPage + sheet hide quote/on-request price", () => {
    const page = read("../../pages/MarketplaceMenuPage.vue");
    expect(page).toContain("priceOnRequest");
    const sheet = read("../../components/MarketplaceOptionGroupSheet.vue");
    expect(sheet).toContain("priceOnRequest");
  });

  it("StepDishes validates grouped variant stock", () => {
    const src = read("../../onboarding/StepDishes.vue");
    expect(src).toContain('groupOptionFieldKey(group, opt, "stock_qty")');
  });

  it("clone resets variant stock/availability like dish stock", () => {
    const src = read("../../onboarding/StepDishes.vue");
    const clone = src.split("const cloneDish")[1].split("const comboPicker")[0];
    expect(clone).toContain("stock_qty: null");
    expect(clone).toContain("is_available: true");
    // both ungrouped and grouped variant rows
    expect(clone.split("stock_qty: null").length - 1).toBeGreaterThanOrEqual(3);
  });
});
