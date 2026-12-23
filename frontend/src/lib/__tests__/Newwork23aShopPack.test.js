/**
 * Newwork23 Track A proof (FE): other-business Phase 1 shop pack.
 * - generic "other" type is a shop everywhere (vocabulary, delivery
 *   wording, marketplace lens taxonomy);
 * - unknown non-blank types fail closed to shop wording, never
 *   "kitchen preparing" / restaurant nouns;
 * - allergen + cuisine surfaces only for food-ish types.
 */
import { describe, it, expect, vi } from "vitest";

vi.mock("../../composables/useI18n", () => ({
  useI18n: () => ({ t: (k) => k }),
}));
vi.mock("../../stores/tenant", () => ({
  useTenantStore: () => ({ businessType: "restaurant" }),
}));

import { pickupLabelKey } from "../deliveryVocab";
import {
  BUSINESS_TYPES,
  SHOP_BUSINESS_TYPES,
  isShopBusinessType,
  showsAllergens,
  showsCuisine,
} from "../verticals";
import { useVocabulary } from "../../composables/useVocabulary";

describe("newwork23a shop pack taxonomy", () => {
  it("includes the generic other type as a shop", () => {
    expect(BUSINESS_TYPES).toContain("other");
    expect(SHOP_BUSINESS_TYPES).toContain("other");
    expect(isShopBusinessType("other")).toBe(true);
    expect(isShopBusinessType("retail")).toBe(true);
    expect(isShopBusinessType("restaurant")).toBe(false);
    expect(isShopBusinessType("cafe")).toBe(false);
  });

  it("unknown non-blank type fails closed to shop, blank stays restaurant", () => {
    expect(isShopBusinessType("clothing")).toBe(true);
    expect(isShopBusinessType("")).toBe(false);
    expect(isShopBusinessType(null)).toBe(false);
    expect(isShopBusinessType(undefined)).toBe(false);
  });

  it("allergens only for food-ish types", () => {
    for (const bt of ["restaurant", "cafe", "bakery", "grocery", ""]) {
      expect(showsAllergens(bt)).toBe(true);
    }
    for (const bt of ["retail", "pharmacy", "other", "clothing"]) {
      expect(showsAllergens(bt)).toBe(false);
    }
  });

  it("cuisine only for restaurant/cafe (blank legacy included)", () => {
    expect(showsCuisine("restaurant")).toBe(true);
    expect(showsCuisine("cafe")).toBe(true);
    expect(showsCuisine("")).toBe(true);
    for (const bt of ["bakery", "grocery", "retail", "pharmacy", "other"]) {
      expect(showsCuisine(bt)).toBe(false);
    }
  });

  it("delivery wording: other/unknown read store, never kitchen", () => {
    for (const bt of ["other", "clothing"]) {
      expect(pickupLabelKey(bt, "at")).toBe("deliveryVocab.atPickupStore");
      expect(pickupLabelKey(bt, "preparing")).toBe("deliveryVocab.preparingStore");
      expect(pickupLabelKey(bt, "collect")).toBe("deliveryVocab.collectStore");
    }
    expect(pickupLabelKey("", "preparing")).toBe("deliveryVocab.preparingRestaurant");
    expect(pickupLabelKey("cafe", "preparing")).toBe("deliveryVocab.preparingRestaurant");
  });

  it("vocabulary: other/unknown read catalog, blank/restaurant read menu", () => {
    expect(useVocabulary(() => "other").isShop.value).toBe(true);
    expect(useVocabulary(() => "other").catalog.value).toBe("vocabulary.shop.catalog");
    expect(useVocabulary(() => "clothing").isShop.value).toBe(true);
    expect(useVocabulary(() => "restaurant").isShop.value).toBe(false);
    expect(useVocabulary(() => "restaurant").catalog.value).toBe(
      "vocabulary.restaurant.catalog",
    );
  });
});
