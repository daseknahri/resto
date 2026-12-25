/**
 * Heavy53 C store: shop vocab round 8.
 * - Cart checkout errors read "contact the restaurant" /
 *   "outside the restaurant's delivery area" / "This restaurant
 *   isn't accepting new orders" for shops.
 * - Marketplace order-status cancel failure read "call the
 *   restaurant" for shops.
 * Existing neutral keys are reused; restaurant/cafe/blank keep the
 * restaurant wording.
 */
import { describe, it, expect } from "vitest";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, resolve } from "node:path";
import {
  cancelFailedLabelKey,
  checkoutErrorLabelKey,
  deliveryOutOfRangeLabelKey,
  orderingPausedLabelKey,
} from "../deliveryVocab";

const here = dirname(fileURLToPath(import.meta.url));
const src = (rel) => readFileSync(resolve(here, rel), "utf8");

describe("Heavy53c store vocab", () => {
  it("cart checkout errors follow business type", () => {
    expect(checkoutErrorLabelKey("retail")).toBe("mktMenu.orderError");
    expect(checkoutErrorLabelKey("pharmacy")).toBe("mktMenu.orderError");
    expect(checkoutErrorLabelKey("restaurant"))
      .toBe("cartPage.genericCheckoutError");
    expect(checkoutErrorLabelKey("cafe"))
      .toBe("cartPage.genericCheckoutError");
    expect(checkoutErrorLabelKey(""))
      .toBe("cartPage.genericCheckoutError");
    expect(deliveryOutOfRangeLabelKey("retail"))
      .toBe("apiClient.deliveryOutOfRange");
    expect(deliveryOutOfRangeLabelKey("restaurant"))
      .toBe("cartPage.deliveryOutOfRangeError");
    expect(deliveryOutOfRangeLabelKey(""))
      .toBe("cartPage.deliveryOutOfRangeError");
    expect(orderingPausedLabelKey("retail"))
      .toBe("apiClient.orderingPaused");
    expect(orderingPausedLabelKey("restaurant"))
      .toBe("cartPage.orderingPaused");
    expect(orderingPausedLabelKey("")).toBe("cartPage.orderingPaused");
    const cart = src("../../pages/Cart.vue");
    expect(cart).toContain("checkoutErrorLabelKey(tenant.businessType)");
    expect(cart).not.toContain("t('cartPage.genericCheckoutError')");
    expect(cart).toContain(
      "deliveryOutOfRangeLabelKey(tenant.businessType)");
    expect(cart).not.toContain("t('cartPage.deliveryOutOfRangeError')");
    expect(cart).toContain("orderingPausedLabelKey(tenant.businessType)");
    expect(cart).not.toContain("t('cartPage.orderingPaused')");
  });

  it("marketplace cancel failure follows business type", () => {
    expect(cancelFailedLabelKey("retail"))
      .toBe("orderStatus.cancelFailed");
    expect(cancelFailedLabelKey("pharmacy"))
      .toBe("orderStatus.cancelFailed");
    expect(cancelFailedLabelKey("restaurant"))
      .toBe("mktOrderStatus.cancelFailed");
    expect(cancelFailedLabelKey("")).toBe("mktOrderStatus.cancelFailed");
    const page = src("../../pages/MarketplaceOrderStatus.vue");
    expect(page).toContain(
      "cancelFailedLabelKey(order.value?.business_type)");
    expect(page).not.toContain("t('mktOrderStatus.cancelFailed')");
  });
});
