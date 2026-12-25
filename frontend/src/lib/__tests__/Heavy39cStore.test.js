// Heavy39 C store residuals (25 Dec 2026): variant photo joins the
// gallery (thumb tap actually switches hero), bulk/matrix price
// strictness, duplicate-code legacy shapes, gallery URL parity,
// shop-vocab bulk/status labels.
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import {
  applyVariantBulkPrice, findDuplicateCodes, galleryImages,
  selectedVariantImage, variantGalleryImages, variantMatrixRows,
} from "../shopCatalog";
import { ownerOrderLabelKey } from "../deliveryVocab";

const src = (rel) => readFileSync(new URL(rel, import.meta.url), "utf8");
const dishPage = src("../../pages/DishPage.vue");
const ownerOrders = src("../../pages/OwnerOrders.vue");
const ownerHome = src("../../pages/OwnerHome.vue");

describe("Heavy39c variant gallery", () => {
  it("variant photo leads the gallery, deduped and capped", () => {
    const dish = {
      image_url: "https://x.test/cover.jpg",
      gallery_urls: ["https://x.test/red.jpg", "https://x.test/a.jpg"],
    };
    const opts = [{ image_url: "https://x.test/red.jpg" }];
    expect(variantGalleryImages(dish, opts)).toEqual([
      "https://x.test/red.jpg",
      "https://x.test/cover.jpg",
      "https://x.test/a.jpg",
    ]);
    expect(variantGalleryImages(dish, [])).toEqual(galleryImages(dish));
    expect(variantGalleryImages(null, opts)).toEqual([
      "https://x.test/red.jpg",
    ]);
  });

  it("DishPage hero follows the tapped thumb, cart image is safe", () => {
    expect(dishPage).toContain("variantGalleryImages(dish.value, selectedOptionObjects.value)");
    expect(dishPage).toMatch(/heroImage = computed\(\(\) =>\s*selectedGalleryImage\.value/);
    expect(dishPage).toContain(
      "image_url:        selectedVariantImage(selectedOptionObjects.value)");
  });

  it("gallery/variant URLs drop non-strings, over-long and blob/file", () => {
    const long = `https://x.test/${"a".repeat(500)}.jpg`;
    const dish = {
      image_url: { url: "https://x.test/cover.jpg" },
      gallery_urls: [long, "blob:https://x.test/1", "file:///etc/passwd",
        "https://x.test/ok.jpg"],
    };
    expect(galleryImages(dish)).toEqual(["https://x.test/ok.jpg"]);
    expect(selectedVariantImage([{ image_url: long }])).toBe("");
    expect(selectedVariantImage([{ image_url: "blob:x" }])).toBe("");
  });
});

describe("Heavy39c bulk/matrix price strictness", () => {
  it("bulk price refuses boolean/blank/array/over-max, changes nothing", () => {
    const dish = { option_groups: [{ options: [{ price_absolute: 10 }] }] };
    for (const bad of [true, "  ", [], 1000000, "1000000"]) {
      expect(applyVariantBulkPrice(dish, bad)).toBe(0);
      expect(dish.option_groups[0].options[0].price_absolute).toBe(10);
    }
    expect(applyVariantBulkPrice(dish, "149.5")).toBe(1);
    expect(dish.option_groups[0].options[0].price_absolute).toBe(149.5);
  });

  it("matrix rows refuse boolean price/stock and clamp over-max", () => {
    const rows = variantMatrixRows(["M"], ["Red"], {
      priceAbsolute: true, stockQty: true,
    });
    expect(rows[0].price_absolute).toBeNull();
    expect(rows[0].stock_qty).toBeNull();
    const clamped = variantMatrixRows(["M"], ["Red"], {
      priceAbsolute: 1000000,
    });
    expect(clamped[0].price_absolute).toBe(999999.99);
  });

  it("duplicate-code report survives legacy non-array shapes", () => {
    expect(findDuplicateCodes(null)).toEqual([]);
    expect(findDuplicateCodes("nope")).toEqual([]);
    expect(findDuplicateCodes([
      { name: "A", attributes: { sku: "X1" }, options: { sku: "X1" },
        option_groups: "nope" },
      { name: "B", attributes: { sku: "x1" } },
    ])).toEqual([{ field: "sku", code: "x1", sources: ["A", "B"] }]);
  });
});

describe("Heavy39c shop-vocab bulk/status labels", () => {
  it("bulk variants read packed for shops, ready for restaurants", () => {
    for (const [variant, shopKey, foodKey] of [
      ["markAll", "ownerOrders.markAllPacked", "ownerOrders.markAllReady"],
      ["bulkTitle", "ownerOrders.bulkPackedConfirmTitle",
        "ownerOrders.bulkReadyConfirmTitle"],
      ["bulkBody", "ownerOrders.bulkPackedConfirmBody",
        "ownerOrders.bulkReadyConfirmBody"],
      ["bulkDone", "ownerOrders.bulkPackedDone", "ownerOrders.bulkReadyDone"],
      ["bulkPartial", "ownerOrders.bulkPackedPartial",
        "ownerOrders.bulkReadyPartial"],
      ["bulkFailed", "ownerOrders.bulkPackedFailed",
        "ownerOrders.bulkReadyFailed"],
    ]) {
      expect(ownerOrderLabelKey("retail", variant)).toBe(shopKey);
      expect(ownerOrderLabelKey("pharmacy", variant)).toBe(shopKey);
      expect(ownerOrderLabelKey("restaurant", variant)).toBe(foodKey);
      expect(ownerOrderLabelKey("", variant)).toBe(foodKey);
    }
  });

  it("OwnerOrders tab/bulk and OwnerHome status use the helper", () => {
    expect(ownerOrders).toContain(
      '{ value: "preparing", label: t(ownerOrderLabelKey(tenant.businessType, "preparing"))');
    expect(ownerOrders).toContain(
      't(ownerOrderLabelKey(tenant.businessType, "markAll")');
    expect(ownerOrders).toContain(
      'ownerOrderLabelKey(tenant.businessType, "bulkTitle")');
    expect(ownerOrders).not.toContain("t('ownerOrders.markAllReady'");
    expect(ownerHome).toContain(
      'preparing: t(ownerOrderLabelKey(tenant.businessType, "preparing"))');
  });

  it("packed bulk keys exist in en/fr/ar", () => {
    for (const lang of ["en", "fr", "ar"]) {
      const text = src(`../../i18n/messages-${lang}.js`);
      for (const key of ["markAllPacked", "bulkPackedConfirmTitle",
        "bulkPackedConfirmBody", "bulkPackedDone", "bulkPackedPartial",
        "bulkPackedFailed"]) {
        expect(text, `${lang}:${key}`).toContain(key);
      }
    }
  });
});
