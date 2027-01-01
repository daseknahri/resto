/**
 * next147-A2 P2 staff confirmer + TTC (jyoti YES 1 Jan 2027).
 * Source-scanned doors/presets; BE confirm permission cells live in
 * backend/tests/test_next147_a1_tier_matrix.py.
 */
import { describe, it, expect } from "vitest";

import staffSrc from "../../pages/OwnerStaffPage.vue?raw";
import ordersSrc from "../../pages/OwnerOrders.vue?raw";
import homeSrc from "../../pages/Home.vue?raw";
import pricingSrc from "../../lib/pricing.js?raw";

describe("P2 confirmer preset + money doors", () => {
  it("void preset OFF everywhere in staff page", () => {
    expect(staffSrc).not.toContain("void_orders: true");
    expect(staffSrc).toContain("void_orders: false");
  });

  it("P2 perm toggles are manage_orders only", () => {
    expect(staffSrc).toMatch(
      /isOnlineOrdering[\s\S]{0,160}filter\(\(p\) => p\.key === "manage_orders"\)/,
    );
  });

  it("confirmer sees no money doors on owner-orders", () => {
    expect(ordersSrc).toContain("const canSeeMoney = computed(() => session.canViewRevenue)");
    // revenue stat, export, refund-due, refund-cancel, mark-paid
    expect(ordersSrc.match(/canSeeMoney/g).length).toBeGreaterThanOrEqual(6);
  });

  it("prices labelled TTC, client pays printed number", () => {
    expect(homeSrc).toContain('TTC / {{ t("pricing.period." + plan.period) }}');
    expect(pricingSrc).toContain("99 MAD TTC/mo");
    expect(pricingSrc).toContain("149 MAD TTC/mo");
    expect(pricingSrc).toContain("249 MAD");
  });
});
