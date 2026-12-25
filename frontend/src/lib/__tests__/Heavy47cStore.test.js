/**
 * Heavy47 C store: shop vocab leakage on customer storefront.
 * - Product not-found CTA read "Menu" for shops.
 * - Cart menu-temporarily-disabled error read "Menu is temporarily
 *   unavailable." for shops. Existing neutral keys are reused;
 *   restaurant/cafe/blank keep the restaurant wording.
 */
import { describe, it, expect } from "vitest";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, resolve } from "node:path";
import {
  catalogNavLabelKey,
  catalogUnavailableLabelKey,
} from "../deliveryVocab";

const here = dirname(fileURLToPath(import.meta.url));
const src = (rel) => readFileSync(resolve(here, rel), "utf8");

describe("Heavy47c store vocab", () => {
  it("product not-found nav label follows business type", () => {
    expect(catalogNavLabelKey("retail")).toBe("vocabulary.shop.catalog");
    expect(catalogNavLabelKey("grocery")).toBe("vocabulary.shop.catalog");
    expect(catalogNavLabelKey("pharmacy")).toBe("vocabulary.shop.catalog");
    expect(catalogNavLabelKey("other")).toBe("vocabulary.shop.catalog");
    expect(catalogNavLabelKey("restaurant")).toBe("customerLayout.navMenu");
    expect(catalogNavLabelKey("cafe")).toBe("customerLayout.navMenu");
    expect(catalogNavLabelKey("")).toBe("customerLayout.navMenu");
    const page = src("../../pages/DishPage.vue");
    expect(page).toContain("catalogNavLabelKey(tenant.businessType)");
    expect(page).not.toContain("t('customerLayout.navMenu')");
  });

  it("cart temporarily-unavailable error follows business type", () => {
    expect(catalogUnavailableLabelKey("retail")).toBe(
      "menuSelect.temporarilyUnavailable");
    expect(catalogUnavailableLabelKey("pharmacy")).toBe(
      "menuSelect.temporarilyUnavailable");
    expect(catalogUnavailableLabelKey("other")).toBe(
      "menuSelect.temporarilyUnavailable");
    expect(catalogUnavailableLabelKey("restaurant")).toBe(
      "cartPage.menuTemporarilyUnavailable");
    expect(catalogUnavailableLabelKey("cafe")).toBe(
      "cartPage.menuTemporarilyUnavailable");
    expect(catalogUnavailableLabelKey("")).toBe(
      "cartPage.menuTemporarilyUnavailable");
    const cart = src("../../pages/Cart.vue");
    expect(cart).toContain("catalogUnavailableLabelKey(tenant.businessType)");
    expect(cart).not.toContain("t('cartPage.menuTemporarilyUnavailable')");
  });
});
