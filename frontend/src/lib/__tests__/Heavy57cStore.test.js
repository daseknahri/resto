/**
 * Heavy57 C store.
 * - Delivery-card truth: an explicitly all-zero delivery pricing
 *   config is UNCONFIGURED (backend refuses checkout delivery with
 *   delivery_fee_unconfigured; deliveryFeeUnconfigured already
 *   flags it), but deliveryCardPricing called it 'free', so the
 *   marketplace card + menu header advertised "Free delivery" for
 *   a tenant whose delivery cannot be ordered at all.
 * - SEO business JSON-LD truth: an unknown non-blank business_type
 *   fell back to schema Restaurant (shop vocab fails closed
 *   elsewhere, e.g. isShopBusinessType / PWA manifest); every
 *   tenant type emitted hasMenu (a Store/Pharmacy/GroceryStore has
 *   no menu); opening-hours specs passed invalid times through;
 *   aggregateRating passed out-of-range averages / fractional
 *   counts; priceRange passed unbounded "$" strings.
 */
import { describe, it, expect } from "vitest";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, resolve } from "node:path";
import { deliveryCardPricing } from "../deliveryPricing";
import {
  seoBusinessType,
  seoHasMenu,
  seoOpeningHours,
  seoPriceRange,
  seoAggregateRating,
} from "../seoBusiness";

const here = dirname(fileURLToPath(import.meta.url));
const src = (rel) => readFileSync(resolve(here, rel), "utf8");

describe("Heavy57c delivery-card truth", () => {
  it("explicit all-zero pricing is unconfigured, never free", () => {
    expect(deliveryCardPricing({
      delivery_fee: "0", delivery_base_fee: "0",
      delivery_per_km: "0", delivery_free_over: "100",
    })).toEqual({ kind: "unconfigured", freeOver: 0 });
    expect(deliveryCardPricing({ delivery_fee: "0" }).kind)
      .toBe("unconfigured");
  });

  it("configured pricing readings are unchanged", () => {
    // Base alone is configured and never charged without per-km.
    expect(deliveryCardPricing({
      delivery_fee: "0", delivery_base_fee: "5",
      delivery_per_km: "0", delivery_free_over: "50",
    })).toEqual({ kind: "free", freeOver: 0 });
    expect(deliveryCardPricing({
      delivery_fee: "15.00", delivery_base_fee: "0",
      delivery_per_km: "0", delivery_free_over: "100",
    })).toEqual({ kind: "flat", fee: 15, freeOver: 100 });
    expect(deliveryCardPricing({
      delivery_fee: "0", delivery_base_fee: "8.00",
      delivery_per_km: "2.50", delivery_free_over: "0",
    })).toEqual({ kind: "distance", from: 8, freeOver: 0 });
    // No pricing keys at all: old flat-only reading stays.
    expect(deliveryCardPricing({}).kind).toBe("free");
  });

  it("card and header never say free for unconfigured pricing", () => {
    const card = src("../../pages/Marketplace.vue");
    expect(card).toContain("deliveryCardPricing(r).kind === 'free'");
    const header = src("../../components/MarketplaceMenuHeader.vue");
    expect(header).toContain("deliveryPricing.kind !== 'unconfigured'");
  });
});

describe("Heavy57c SEO business truth", () => {
  it("unknown non-blank type is a Store, blank stays Restaurant", () => {
    expect(seoBusinessType("restaurant")).toBe("Restaurant");
    expect(seoBusinessType("cafe")).toBe("CafeOrCoffeeShop");
    expect(seoBusinessType("bakery")).toBe("Bakery");
    expect(seoBusinessType("grocery")).toBe("GroceryStore");
    expect(seoBusinessType("retail")).toBe("Store");
    expect(seoBusinessType("pharmacy")).toBe("Pharmacy");
    expect(seoBusinessType("other")).toBe("Store");
    expect(seoBusinessType("cosmetics")).toBe("Store");
    expect(seoBusinessType("")).toBe("Restaurant");
    expect(seoBusinessType(null)).toBe("Restaurant");
  });

  it("hasMenu only for food types", () => {
    expect(seoHasMenu("restaurant")).toBe(true);
    expect(seoHasMenu("cafe")).toBe(true);
    expect(seoHasMenu("bakery")).toBe(true);
    expect(seoHasMenu("")).toBe(true);
    expect(seoHasMenu("grocery")).toBe(false);
    expect(seoHasMenu("retail")).toBe(false);
    expect(seoHasMenu("pharmacy")).toBe(false);
    expect(seoHasMenu("cosmetics")).toBe(false);
  });

  it("opening hours drop invalid times, keep overnight", () => {
    const specs = seoOpeningHours({
      mon: { enabled: true, open: "09:00", close: "22:00" },
      tue: { enabled: true, open: "25:99", close: "22:00" },
      wed: { enabled: true, open: "18:00", close: "02:00" },
      thu: { enabled: false, open: "09:00", close: "22:00" },
      fri: { enabled: true, open: "9h00", close: "22:00" },
      sat: { enabled: true, open: "09:00", close: "09:00" },
    });
    expect(specs.map((s) => s.dayOfWeek)).toEqual([
      "https://schema.org/Monday",
      "https://schema.org/Wednesday",
    ]);
    expect(specs[1].closes).toBe("02:00");
    expect(seoOpeningHours(null)).toEqual([]);
  });

  it("price range and rating stay inside schema truth", () => {
    expect(seoPriceRange(2)).toBe("$$");
    expect(seoPriceRange("$$$")).toBe("$$$");
    expect(seoPriceRange("$$$$$$")).toBe("");
    expect(seoPriceRange(5)).toBe("");
    expect(seoPriceRange("")).toBe("");
    expect(seoAggregateRating({ average: 4.5, count: 12 })).toEqual({
      "@type": "AggregateRating", ratingValue: 4.5, reviewCount: 12,
    });
    expect(seoAggregateRating({ average: 9, count: 12 })).toBeNull();
    expect(seoAggregateRating({ average: 0, count: 12 })).toBeNull();
    expect(seoAggregateRating({ average: 4.5, count: 0 })).toBeNull();
    expect(seoAggregateRating({ average: 4.5, count: 2.5 })).toBeNull();
    expect(seoAggregateRating(null)).toBeNull();
  });

  it("useSeoMeta wires the shared business truth", () => {
    const page = src("../../composables/useSeoMeta.js");
    expect(page).toContain("seoBusinessType(businessType)");
    expect(page).toContain("seoHasMenu(businessType)");
    expect(page).toContain("seoOpeningHours(");
    expect(page).toContain("seoAggregateRating(");
    expect(page).not.toContain("BUSINESS_TYPE_SCHEMA_MAP");
  });
});
