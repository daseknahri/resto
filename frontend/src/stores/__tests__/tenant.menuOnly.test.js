/**
 * Menu-only product mode (online menu + WhatsApp ordering, no POS):
 * tenant store getters. Menu-only is NOT browse-only — orders DO happen,
 * on WhatsApp — so add-to-cart must stay enabled.
 */
import { describe, it, expect, vi, beforeEach } from "vitest";
import { setActivePinia, createPinia } from "pinia";
import { useTenantStore } from "../tenant";

vi.mock("../../lib/api", () => ({
  default: { get: vi.fn(), post: vi.fn() },
}));
vi.mock("../../lib/staleCache", () => ({
  readCache: vi.fn(() => null),
  isFresh: vi.fn(() => false),
  writeCache: vi.fn(),
}));
vi.mock("../../i18n/translate", () => ({
  translate: (key) => key,
}));

describe("useTenantStore menu-only mode", () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    vi.clearAllMocks();
  });

  it("profile.menu_only_mode → isMenuOnlyMode, whatsapp_only entitlements", () => {
    const store = useTenantStore();
    store.meta = {
      plan: { can_checkout: true, can_whatsapp_order: true },
      profile: { menu_only_mode: true },
    };
    expect(store.isMenuOnlyMode).toBe(true);
    expect(store.isBrowseOnlyPlan).toBe(false);
    const e = store.entitlements;
    expect(e.ordering_mode).toBe("whatsapp_only");
    expect(e.can_whatsapp_order).toBe(true);
    expect(e.can_checkout).toBe(false);
    expect(e.can_in_app_order).toBe(false);
    expect(e.can_order).toBe(true);
  });

  it("server entitlements whatsapp_only → isMenuOnlyMode", () => {
    const store = useTenantStore();
    store.meta = {
      entitlements: { ordering_mode: "whatsapp_only", menu_only_mode: true },
      profile: {},
    };
    expect(store.isMenuOnlyMode).toBe(true);
    expect(store.isBrowseOnlyPlan).toBe(false);
  });

  it("default tenant is full product", () => {
    const store = useTenantStore();
    store.meta = { plan: { can_checkout: true }, profile: {} };
    expect(store.isMenuOnlyMode).toBe(false);
  });

  it("three products: productCode by tier", () => {
    const store = useTenantStore();
    store.meta = { entitlements: { product_code: "online_ordering", tier_code: "growth",
      product_capabilities: { wallet: true, pos: false } }, profile: {} };
    expect(store.productCode).toBe("online_ordering");
    expect(store.isOnlineOrdering).toBe(true);
    expect(store.productCapabilities.wallet).toBe(true);
    store.meta = { plan: { can_checkout: true }, profile: { menu_only_mode: true } };
    expect(store.productCode).toBe("menu_whatsapp");
    store.meta = { entitlements: { tier_code: "growth" }, profile: {} };
    expect(store.productCode).toBe("online_ordering");
    store.meta = { entitlements: { tier_code: "pro" }, profile: {} };
    expect(store.productCode).toBe("full_pos");
  });

  it("unknown/missing tier fails closed to menu_whatsapp (21 Dec 2026)", () => {
    const store = useTenantStore();
    store.meta = { entitlements: { tier_code: "enterprise" }, profile: {} };
    expect(store.productCode).toBe("menu_whatsapp");
    store.meta = { entitlements: {}, profile: {} };
    expect(store.productCode).toBe("menu_whatsapp");
    store.meta = { profile: {} };
    expect(store.productCode).toBe("menu_whatsapp");
  });

  it("browse-only plan is not menu-only mode", () => {
    const store = useTenantStore();
    store.meta = { plan: {}, profile: {} };
    expect(store.isBrowseOnlyPlan).toBe(true);
    expect(store.isMenuOnlyMode).toBe(false);
  });
});
