/**
 * Heavy52 C store: shop vocab round 7.
 * - Marketplace search no-match hint + browse-all read "dishes".
 * - Marketplace auto-promo row read "Restaurant offer".
 * - Wallet-unavailable copy read "call the restaurant" (cart +
 *   marketplace + pay-now panel).
 * - Guest-COD body read "before we start cooking" (cart).
 * Existing neutral keys are reused; restaurant/cafe/blank keep the
 * restaurant wording.
 */
import { describe, it, expect } from "vitest";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, resolve } from "node:path";
import {
  autoPromoLabelKey,
  browseAllLabelKey,
  guestCodBodyKey,
  searchNoMatchHintKey,
  walletUnavailableLabelKey,
} from "../deliveryVocab";

const here = dirname(fileURLToPath(import.meta.url));
const src = (rel) => readFileSync(resolve(here, rel), "utf8");

describe("Heavy52c store vocab", () => {
  it("marketplace search/browse labels follow business type", () => {
    expect(searchNoMatchHintKey("retail")).toBe("mktMenu.noMatchDish");
    expect(searchNoMatchHintKey("pharmacy")).toBe("mktMenu.noMatchDish");
    expect(searchNoMatchHintKey("restaurant"))
      .toBe("mktMenu.noMatchHint");
    expect(searchNoMatchHintKey("cafe")).toBe("mktMenu.noMatchHint");
    expect(searchNoMatchHintKey("")).toBe("mktMenu.noMatchHint");
    expect(browseAllLabelKey("retail")).toBe("vocabulary.shop.catalog");
    expect(browseAllLabelKey("restaurant")).toBe("mktMenu.browseAll");
    expect(browseAllLabelKey("")).toBe("mktMenu.browseAll");
    const mkt = src("../../pages/MarketplaceMenuPage.vue");
    expect(mkt).toContain(
      "searchNoMatchHintKey(restaurant.value?.business_type)");
    expect(mkt).not.toContain("t('mktMenu.noMatchHint'");
    expect(mkt).toContain(
      "browseAllLabelKey(restaurant.value?.business_type)");
    expect(mkt).not.toContain("t('mktMenu.browseAll')");
  });

  it("auto-promo + wallet labels follow business type", () => {
    expect(autoPromoLabelKey("retail")).toBe("cartPage.promoDiscount");
    expect(autoPromoLabelKey("pharmacy")).toBe("cartPage.promoDiscount");
    expect(autoPromoLabelKey("restaurant"))
      .toBe("mktMenu.autoPromoDiscount");
    expect(autoPromoLabelKey("")).toBe("mktMenu.autoPromoDiscount");
    const totals = src("../../components/MarketplaceCheckoutTotals.vue");
    expect(totals).toContain("autoPromoLabelKey(businessType)");
    expect(totals).not.toContain("t('mktMenu.autoPromoDiscount')");
    expect(walletUnavailableLabelKey("retail", "cartPage.walletUnavailable"))
      .toBe("customerAccount.walletUnavailableBody");
    expect(walletUnavailableLabelKey(
      "restaurant", "cartPage.walletUnavailable"))
      .toBe("cartPage.walletUnavailable");
    expect(walletUnavailableLabelKey("", "mktMenu.walletUnavailable"))
      .toBe("mktMenu.walletUnavailable");
    const cart = src("../../pages/Cart.vue");
    expect(cart).toContain(
      "walletUnavailableLabelKey(tenant.businessType");
    expect(cart).not.toContain("t('cartPage.walletUnavailable')");
    const mkt = src("../../pages/MarketplaceMenuPage.vue");
    expect(mkt).toContain(
      "walletUnavailableLabelKey(restaurant.value?.business_type");
    expect(mkt).not.toContain("t('mktMenu.walletUnavailable')");
    const payNow = src("../../components/MarketplaceCheckoutPayNow.vue");
    expect(payNow).toContain("walletUnavailableLabelKey(businessType");
    expect(payNow).not.toContain("t('mktMenu.walletUnavailable')");
  });

  it("guest-cod body follows business type", () => {
    expect(guestCodBodyKey("retail"))
      .toBe("cartPage.guestCodConfirmCallNote");
    expect(guestCodBodyKey("pharmacy"))
      .toBe("cartPage.guestCodConfirmCallNote");
    expect(guestCodBodyKey("restaurant")).toBe("cartPage.guestCodBody");
    expect(guestCodBodyKey("cafe")).toBe("cartPage.guestCodBody");
    expect(guestCodBodyKey("")).toBe("cartPage.guestCodBody");
    const cart = src("../../pages/Cart.vue");
    expect(cart).toContain("guestCodBodyKey(tenant.businessType)");
    expect(cart).not.toContain("t('cartPage.guestCodBody')");
  });
});
