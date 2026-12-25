/**
 * Heavy50 C store: shop vocab round 5.
 * - Cart menu-only (WhatsApp) note + contact error read "confirmed
 *   by the restaurant" for shops.
 * - Marketplace share aria-label read "Share dish" for shops.
 * - Order-status back link read "Back to menu" for shops.
 * - MenuSelect hero kicker read "Menu browsing" for shops.
 * Existing neutral keys are reused; restaurant/cafe/blank keep the
 * restaurant wording.
 */
import { describe, it, expect } from "vitest";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, resolve } from "node:path";
import {
  backToCatalogLabelKey,
  catalogKickerKey,
  shareItemLabelKey,
  whatsappConfirmNoteKey,
  whatsappContactKey,
} from "../deliveryVocab";

const here = dirname(fileURLToPath(import.meta.url));
const src = (rel) => readFileSync(resolve(here, rel), "utf8");

describe("Heavy50c store vocab", () => {
  it("whatsapp confirm note/contact follow business type", () => {
    expect(whatsappConfirmNoteKey("retail")).toBe("cartPage.menuOnlyBody");
    expect(whatsappConfirmNoteKey("pharmacy")).toBe("cartPage.menuOnlyBody");
    expect(whatsappConfirmNoteKey("restaurant"))
      .toBe("cartPage.menuOnlyNote");
    expect(whatsappConfirmNoteKey("cafe")).toBe("cartPage.menuOnlyNote");
    expect(whatsappConfirmNoteKey("")).toBe("cartPage.menuOnlyNote");
    expect(whatsappContactKey("retail"))
      .toBe("cartPage.guestCodContactRequired");
    expect(whatsappContactKey("restaurant"))
      .toBe("cartPage.menuOnlyContactRequired");
    expect(whatsappContactKey("")).toBe("cartPage.menuOnlyContactRequired");
    const cart = src("../../pages/Cart.vue");
    expect(cart).toContain("whatsappConfirmNoteKey(tenant.businessType)");
    expect(cart).not.toContain("t('cartPage.menuOnlyNote')");
    expect(cart).toContain("whatsappContactKey(tenant.businessType)");
    expect(cart).not.toContain("t('cartPage.menuOnlyContactRequired')");
  });

  it("marketplace share label follows business type", () => {
    expect(shareItemLabelKey("retail")).toBe("mktMenu.share");
    expect(shareItemLabelKey("pharmacy")).toBe("mktMenu.share");
    expect(shareItemLabelKey("restaurant")).toBe("mktMenu.shareDish");
    expect(shareItemLabelKey("cafe")).toBe("mktMenu.shareDish");
    expect(shareItemLabelKey("")).toBe("mktMenu.shareDish");
    const mkt = src("../../pages/MarketplaceMenuPage.vue");
    expect(mkt).toContain(
      "shareItemLabelKey(restaurant.value?.business_type)");
    expect(mkt).not.toContain("t('mktMenu.shareDish')");
  });

  it("order-status back link + menu-select kicker follow type", () => {
    expect(backToCatalogLabelKey("retail")).toBe("vocabulary.shop.catalog");
    expect(backToCatalogLabelKey("pharmacy"))
      .toBe("vocabulary.shop.catalog");
    expect(backToCatalogLabelKey("restaurant"))
      .toBe("orderStatus.backToMenu");
    expect(backToCatalogLabelKey("")).toBe("orderStatus.backToMenu");
    const status = src("../../pages/OrderStatus.vue");
    expect(status).toContain(
      "backToCatalogLabelKey(tenant.businessType)");
    expect(status).not.toContain('t("orderStatus.backToMenu")');
    expect(catalogKickerKey("retail")).toBe("vocabulary.shop.catalog");
    expect(catalogKickerKey("restaurant")).toBe("menu.kicker");
    expect(catalogKickerKey("")).toBe("menu.kicker");
    const select = src("../../pages/MenuSelect.vue");
    expect(select).toContain("catalogKickerKey(tenant.businessType)");
    expect(select).not.toContain("t('menu.kicker')");
  });
});
