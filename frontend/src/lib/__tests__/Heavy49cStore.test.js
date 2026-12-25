/**
 * Heavy49 C store: shop vocab leakage round 4.
 * - Sold-out toast read "This dish is currently sold out." for
 *   shops on DishPage + MarketplaceMenuPage.
 * - Lead-page share label read "Share this restaurant" for shops
 *   (heavy45 fixed the marketplace share label only).
 * - Cart menu_unpublished error read "Menu is not published yet."
 *   for shops.
 * Existing neutral keys are reused; restaurant/cafe/blank keep
 * the restaurant wording.
 */
import { describe, it, expect } from "vitest";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, resolve } from "node:path";
import {
  shareLabelKey,
  soldOutToastKey,
  unpublishedCatalogLabelKey,
} from "../deliveryVocab";

const here = dirname(fileURLToPath(import.meta.url));
const src = (rel) => readFileSync(resolve(here, rel), "utf8");

describe("Heavy49c store vocab", () => {
  it("sold-out toast follows business type", () => {
    expect(soldOutToastKey("retail")).toBe("menu.soldOut");
    expect(soldOutToastKey("pharmacy")).toBe("menu.soldOut");
    expect(soldOutToastKey("grocery")).toBe("menu.soldOut");
    expect(soldOutToastKey("restaurant")).toBe("menu.soldOutToast");
    expect(soldOutToastKey("cafe")).toBe("menu.soldOutToast");
    expect(soldOutToastKey("")).toBe("menu.soldOutToast");
    const dish = src("../../pages/DishPage.vue");
    expect(dish).toContain("soldOutToastKey(tenant.businessType)");
    expect(dish).not.toContain("t('menu.soldOutToast')");
    const mkt = src("../../pages/MarketplaceMenuPage.vue");
    expect(mkt).toContain(
      "soldOutToastKey(restaurant.value?.business_type)");
    expect(mkt).not.toContain("t('menu.soldOutToast')");
  });

  it("lead-page share label follows business type", () => {
    expect(shareLabelKey("retail", "customerLeadPage.shareRestaurant"))
      .toBe("mktMenu.share");
    expect(shareLabelKey("restaurant", "customerLeadPage.shareRestaurant"))
      .toBe("customerLeadPage.shareRestaurant");
    expect(shareLabelKey("retail")).toBe("mktMenu.share");
    expect(shareLabelKey("restaurant")).toBe("mktMenu.shareRestaurant");
    expect(shareLabelKey("")).toBe("mktMenu.shareRestaurant");
    const lead = src("../../pages/CustomerLeadPage.vue");
    expect(lead).toContain(
      "shareLabelKey(tenant.businessType, 'customerLeadPage.shareRestaurant')");
    expect(lead).not.toContain("t('customerLeadPage.shareRestaurant')");
  });

  it("cart unpublished error follows business type", () => {
    expect(unpublishedCatalogLabelKey("retail")).toBe("mktMenu.menuEmpty");
    expect(unpublishedCatalogLabelKey("pharmacy")).toBe("mktMenu.menuEmpty");
    expect(unpublishedCatalogLabelKey("restaurant"))
      .toBe("cartPage.menuNotPublishedYet");
    expect(unpublishedCatalogLabelKey("cafe"))
      .toBe("cartPage.menuNotPublishedYet");
    expect(unpublishedCatalogLabelKey(""))
      .toBe("cartPage.menuNotPublishedYet");
    const cart = src("../../pages/Cart.vue");
    expect(cart).toContain(
      "unpublishedCatalogLabelKey(tenant.businessType)");
    expect(cart).not.toContain("t('cartPage.menuNotPublishedYet')");
  });
});
