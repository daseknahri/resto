/**
 * Heavy42 C store: marketplace checkout closed banner/error read
 * "Restaurant closed" for shops/pharmacies (fresh gap) -- shop types
 * reuse the existing neutral cartPage.restaurantClosed copy
 * ("Currently closed"), restaurant/cafe/blank unchanged.
 */
import { describe, it, expect, vi } from "vitest";
import { mount } from "@vue/test-utils";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, resolve } from "node:path";

vi.mock("../../composables/useI18n", () => ({
  useI18n: () => ({ t: (k, p) => (p ? `${k}:${JSON.stringify(p)}` : k) }),
}));

import MarketplaceCheckoutWarnings from "../../components/MarketplaceCheckoutWarnings.vue";
import { closedLabelKey } from "../deliveryVocab";

const base = {
  fulfillmentType: "pickup", deliveryMinGap: 0, isClosed: true,
  isAuthenticated: true, fmtPrice: (n) => `$${Number(n).toFixed(2)}`,
};
const mountIt = (props = {}) =>
  mount(MarketplaceCheckoutWarnings, { props: { ...base, ...props } });

describe("Heavy42c marketplace closed shop vocabulary", () => {
  it("closedLabelKey branches shop vs restaurant", () => {
    for (const bt of ["retail", "grocery", "bakery", "pharmacy", "other"]) {
      expect(closedLabelKey(bt)).toBe("cartPage.restaurantClosed");
    }
    for (const bt of ["restaurant", "cafe", "", null, undefined]) {
      expect(closedLabelKey(bt)).toBe("mktMenu.restaurantClosed");
    }
  });

  it("warnings banner uses neutral copy for a shop", () => {
    const shop = mountIt({ businessType: "retail" });
    expect(shop.text()).toContain("cartPage.restaurantClosed");
    expect(shop.text()).not.toContain("mktMenu.restaurantClosed");
    const resto = mountIt({ businessType: "restaurant" });
    expect(resto.text()).toContain("mktMenu.restaurantClosed");
    const legacy = mountIt();
    expect(legacy.text()).toContain("mktMenu.restaurantClosed");
  });

  it("marketplace page passes business type and branches the error", () => {
    const here = dirname(fileURLToPath(import.meta.url));
    const src = readFileSync(
      resolve(here, "../../pages/MarketplaceMenuPage.vue"), "utf8");
    expect(src).toContain(':business-type="restaurant?.business_type"');
    expect(src).toContain(
      "checkoutError.value = t(closedLabelKey(restaurant.value?.business_type))");
  });
});
