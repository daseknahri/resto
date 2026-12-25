/**
 * Heavy45 C store: shop/P1 surface leakage + Magic Stic pilot walk.
 * - Waiter route had no requiresCapability meta (tables/reservations/
 *   kitchen did): a P3 shop reached the waiter page by direct URL.
 * - Menu header + lead page reserve entries ignored canWhatsappReserve,
 *   so P1 restaurants lost the WhatsApp reservation entry the nav and
 *   router already allow (shops must stay hidden).
 * - Marketplace header share aria-label read "Share this restaurant"
 *   for shops though the payload carries business_type.
 */
import { describe, it, expect } from "vitest";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, resolve } from "node:path";
import { shareLabelKey } from "../deliveryVocab";

const here = dirname(fileURLToPath(import.meta.url));
const src = (rel) => readFileSync(resolve(here, rel), "utf8");

describe("Heavy45c store surfaces", () => {
  it("waiter route is capability-gated like tables/kitchen", () => {
    const router = src("../../router/index.js");
    const waiter = router.slice(router.indexOf('name: "waiter"') - 200,
      router.indexOf("name: \"waiter\"") + 600);
    expect(waiter).toContain('requiresCapability: "waiter"');
  });

  it("P1 WhatsApp reserve entry shows on menu + lead page", () => {
    const menu = src("../../pages/Menu.vue");
    expect(menu).toContain(
      "tenant.capabilities.reservations || tenant.canWhatsappReserve");
    const lead = src("../../pages/CustomerLeadPage.vue");
    expect(lead).toContain("tenant.canWhatsappReserve");
  });

  it("marketplace share label follows business type", () => {
    expect(shareLabelKey("retail")).toBe("mktMenu.share");
    expect(shareLabelKey("grocery")).toBe("mktMenu.share");
    expect(shareLabelKey("pharmacy")).toBe("mktMenu.share");
    expect(shareLabelKey("other")).toBe("mktMenu.share");
    expect(shareLabelKey("restaurant")).toBe("mktMenu.shareRestaurant");
    expect(shareLabelKey("cafe")).toBe("mktMenu.shareRestaurant");
    expect(shareLabelKey("")).toBe("mktMenu.shareRestaurant");
    const header = src("../../components/MarketplaceMenuHeader.vue");
    expect(header).toContain(
      "shareLabelKey(restaurant?.business_type)");
    expect(header).not.toContain("t('mktMenu.shareRestaurant')");
  });
});
