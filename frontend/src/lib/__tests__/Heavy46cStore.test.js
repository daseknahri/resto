/**
 * Heavy46 C store: shop vocab leakage on customer storefront.
 * - Empty-cart CTA read "Browse menu" for shops (Magic Stic P1
 *   catalogue is not a menu).
 * - Product page loading aria-label read "Loading dish..." for shops.
 * - Cart contact-missing error read "Restaurant contact is not
 *   configured yet." for shops. Existing neutral keys are reused;
 *   restaurant/cafe/blank keep the restaurant wording.
 */
import { describe, it, expect } from "vitest";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, resolve } from "node:path";
import {
  browseCatalogLabelKey,
  loadingItemLabelKey,
  contactMissingLabelKey,
} from "../deliveryVocab";

const here = dirname(fileURLToPath(import.meta.url));
const src = (rel) => readFileSync(resolve(here, rel), "utf8");

describe("Heavy46c store vocab", () => {
  it("empty-cart browse label follows business type", () => {
    expect(browseCatalogLabelKey("retail")).toBe("vocabulary.shop.catalog");
    expect(browseCatalogLabelKey("grocery")).toBe("vocabulary.shop.catalog");
    expect(browseCatalogLabelKey("pharmacy")).toBe("vocabulary.shop.catalog");
    expect(browseCatalogLabelKey("other")).toBe("vocabulary.shop.catalog");
    expect(browseCatalogLabelKey("restaurant")).toBe("cartPage.browseMenu");
    expect(browseCatalogLabelKey("cafe")).toBe("cartPage.browseMenu");
    expect(browseCatalogLabelKey("")).toBe("cartPage.browseMenu");
    const empty = src("../../components/CartEmptyState.vue");
    expect(empty).toContain("browseCatalogLabelKey(tenant.businessType)");
    expect(empty).not.toContain("t('cartPage.browseMenu')");
  });

  it("product loading label follows business type", () => {
    expect(loadingItemLabelKey("retail")).toBe("common.loading");
    expect(loadingItemLabelKey("other")).toBe("common.loading");
    expect(loadingItemLabelKey("restaurant")).toBe("dishPage.loadingDish");
    expect(loadingItemLabelKey("cafe")).toBe("dishPage.loadingDish");
    expect(loadingItemLabelKey("")).toBe("dishPage.loadingDish");
    const page = src("../../pages/DishPage.vue");
    expect(page).toContain("loadingItemLabelKey(tenant.businessType)");
    expect(page).not.toContain("t('dishPage.loadingDish')");
  });

  it("cart contact-missing error follows business type", () => {
    expect(contactMissingLabelKey("retail")).toBe(
      "cartPage.checkoutNotConfigured");
    expect(contactMissingLabelKey("pharmacy")).toBe(
      "cartPage.checkoutNotConfigured");
    expect(contactMissingLabelKey("restaurant")).toBe(
      "cartPage.restaurantContactNotConfigured");
    expect(contactMissingLabelKey("cafe")).toBe(
      "cartPage.restaurantContactNotConfigured");
    expect(contactMissingLabelKey("")).toBe(
      "cartPage.restaurantContactNotConfigured");
    const cart = src("../../pages/Cart.vue");
    expect(cart).toContain("contactMissingLabelKey(tenant.businessType)");
    expect(cart).not.toContain("t('cartPage.restaurantContactNotConfigured')");
  });
});
