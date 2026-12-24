// Store track C P1/P2 tier truth (24 Dec 2026), red first on heavy34:
// - The router capability guard exempted EVERY menu-only tenant from
//   the reservations redirect, so a P1 STORE (retail/grocery/
//   pharmacy/other) opened the WhatsApp table-reservation form by
//   direct /reserve URL although reservations are restaurant-only
//   (CustomerLayout already hid the tab for stores).
// - OwnerOrders showed the kitchen-ticket print button to stores
//   with no kitchen capability (P2 store order dashboard).
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { beforeEach, describe, expect, it } from "vitest";
import { createPinia, setActivePinia } from "pinia";
import { useTenantStore } from "../../stores/tenant";

const read = (rel) =>
  readFileSync(resolve(process.cwd(), "src", rel), "utf8");

function tenantWith(profile) {
  const tenant = useTenantStore();
  tenant.meta = { profile, plan: {}, entitlements: {} };
  return tenant;
}

describe("Store C tier truth", () => {
  beforeEach(() => setActivePinia(createPinia()));

  it("WhatsApp reservations are P1 restaurant/cafe only, never stores", () => {
    for (const bt of ["retail", "grocery", "pharmacy", "other", "bakery"]) {
      const tenant = tenantWith({
        business_type: bt, menu_only_mode: true,
        capabilities: { reservations: false },
      });
      expect(tenant.canWhatsappReserve, bt).toBe(false);
    }
    for (const bt of ["restaurant", "cafe"]) {
      const tenant = tenantWith({
        business_type: bt, menu_only_mode: true,
        capabilities: { reservations: false },
      });
      expect(tenant.canWhatsappReserve, bt).toBe(true);
    }
    // P2 restaurant uses the in-system dashboard, not WhatsApp reserve.
    const p2 = tenantWith({
      business_type: "restaurant", menu_only_mode: false,
      capabilities: { reservations: true },
    });
    expect(p2.canWhatsappReserve).toBe(false);
  });

  it("router reserve exception uses the store-safe getter", () => {
    const router = read("router/index.js");
    expect(router).toContain("tenant.canWhatsappReserve");
    expect(router).not.toContain(
      'to.name === "reserve" && tenant.isMenuOnlyMode');
  });

  it("kitchen ticket button is kitchen-capability gated", () => {
    const orders = read("pages/OwnerOrders.vue");
    expect(orders).toMatch(
      /v-if="tenant\.capabilities\.kitchen !== false"[^>]*\n[^>]*printKitchenTicket/);
  });
});
