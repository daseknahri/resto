/**
 * Heavy48 C store: shop vocab leakage round 3 on customer storefront.
 * - Bottom nav + lead-page CTA read "Menu" for shops (the heavy47
 *   catalogNavLabelKey was never wired there).
 * - MenuSelect kicker/subtitle/empty read "Choose a menu" /
 *   "{count} menus available" / "No menus available" for shops.
 * - Menu empty/loading/back read "The menu is on its way" /
 *   "Loading dishes..." / "All menus" for shops.
 * Existing neutral keys are reused; restaurant/cafe/blank keep
 * the restaurant wording.
 */
import { describe, it, expect } from "vitest";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, resolve } from "node:path";
import {
  catalogNavLabelKey,
  emptyCatalogTitleKey,
  emptyCatalogBodyKey,
  loadingCatalogKey,
  menuSelectKickerKey,
  menuSelectSubtitleKey,
} from "../deliveryVocab";

const here = dirname(fileURLToPath(import.meta.url));
const src = (rel) => readFileSync(resolve(here, rel), "utf8");

describe("Heavy48c store vocab", () => {
  it("nav + lead CTA label follows business type", () => {
    expect(catalogNavLabelKey("retail")).toBe("vocabulary.shop.catalog");
    expect(catalogNavLabelKey("restaurant")).toBe("customerLayout.navMenu");
    const layout = src("../../layouts/CustomerLayout.vue");
    expect(layout).toContain("catalogNavLabelKey(tenant.businessType)");
    expect(layout).not.toContain('t("customerLayout.navMenu")');
    const lead = src("../../pages/CustomerLeadPage.vue");
    expect(lead).toContain("catalogNavLabelKey(tenant.businessType)");
    expect(lead).not.toContain('t("customerLayout.navMenu")');
  });

  it("menu-select kicker/subtitle/empty follow business type", () => {
    expect(menuSelectKickerKey("retail")).toBe("vocabulary.shop.catalog");
    expect(menuSelectKickerKey("pharmacy")).toBe("vocabulary.shop.catalog");
    expect(menuSelectKickerKey("cafe")).toBe("menuSelect.kicker");
    expect(menuSelectKickerKey("")).toBe("menuSelect.kicker");
    expect(menuSelectSubtitleKey("grocery")).toBe(
      "menuSelect.categoryCount");
    expect(menuSelectSubtitleKey("restaurant")).toBe("menuSelect.subtitle");
    expect(emptyCatalogTitleKey("other")).toBe("mktMenu.menuEmpty");
    expect(emptyCatalogTitleKey("restaurant")).toBe("menu.emptyTitle");
    expect(emptyCatalogBodyKey("retail")).toBe("mktMenu.menuEmptyBody");
    expect(emptyCatalogBodyKey("")).toBe("menu.emptyBody");
    const page = src("../../pages/MenuSelect.vue");
    expect(page).toContain("menuSelectKickerKey(tenant.businessType)");
    expect(page).toContain("menuSelectSubtitleKey(tenant.businessType)");
    expect(page).toContain("emptyCatalogTitleKey(tenant.businessType,");
    expect(page).not.toContain("t('menuSelect.kicker')");
    expect(page).not.toContain("t('menuSelect.emptyTitle')");
  });

  it("menu empty/loading/back follow business type", () => {
    expect(loadingCatalogKey("retail")).toBe("common.loading");
    expect(loadingCatalogKey("bakery")).toBe("common.loading");
    expect(loadingCatalogKey("cafe")).toBe("menu.loadingDishes");
    expect(loadingCatalogKey("")).toBe("menu.loadingDishes");
    const page = src("../../pages/Menu.vue");
    expect(page).toContain("emptyCatalogTitleKey(tenant.businessType)");
    expect(page).toContain("emptyCatalogBodyKey(tenant.businessType)");
    expect(page).toContain("loadingCatalogKey(tenant.businessType)");
    expect(page).toContain("catalogNavLabelKey(tenant.businessType)");
    expect(page).not.toContain("t('menu.emptyTitle')");
    expect(page).not.toContain("t('menu.loadingDishes')");
    expect(page).not.toContain("t('menuSelect.backToMenus')");
  });
});
