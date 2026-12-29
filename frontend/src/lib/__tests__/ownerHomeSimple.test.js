import { describe, it, expect } from "vitest";
import { deriveOwnerHome } from "../ownerHomeSimple";

describe("deriveOwnerHome — simple owner home", () => {
  it("first time: setup mode, setup shown, 4 primary cards max", () => {
    const home = deriveOwnerHome({ setupSettled: false });
    expect(home.mode).toBe("setup");
    expect(home.showSetup).toBe(true);
    expect(home.primaryCards).toHaveLength(4);
  });

  it("daily returning owner: setup disappears once settled", () => {
    const home = deriveOwnerHome({ setupSettled: true });
    expect(home.mode).toBe("daily");
    expect(home.showSetup).toBe(false);
  });

  it("P1 primary cards are Menu / WhatsApp / QR / Design, never POS doors", () => {
    const home = deriveOwnerHome({ isMenuOnly: true, pendingOrders: 9 });
    expect(home.primaryCards.map((c) => c.key)).toEqual([
      "menu",
      "whatsapp",
      "qr",
      "design",
    ]);
    // WhatsApp orders are not in-system pending orders: no fake badge.
    expect(home.primaryCards.every((c) => c.badge === 0)).toBe(true);
  });

  it("P2/P3 orders card carries the live pending badge", () => {
    const home = deriveOwnerHome({ pendingOrders: 3 });
    expect(home.primaryCards.find((c) => c.key === "orders").badge).toBe(3);
  });

  it("secondary groups stay collapsed when nothing needs the owner", () => {
    const home = deriveOwnerHome({ setupSettled: true });
    expect(home.groups.every((g) => g.autoOpen === false)).toBe(true);
    expect(home.groups.every((g) => g.badge === 0)).toBe(true);
  });

  it("auto-surface: sold-out / paused / drawer opens Operations with badge", () => {
    for (const input of [
      { soldOutCount: 2 },
      { deliveryPaused: true },
      { menuDisabled: true },
      { drawerOpen: true },
    ]) {
      const ops = deriveOwnerHome(input).groups.find(
        (g) => g.key === "operations"
      );
      expect(ops.autoOpen).toBe(true);
    }
    expect(
      deriveOwnerHome({ soldOutCount: 2 }).groups[0].badge
    ).toBe(2);
  });

  it("auto-surface: new reservations open Insights with badge", () => {
    const insights = deriveOwnerHome({ newReservations: 1 }).groups.find(
      (g) => g.key === "insights"
    );
    expect(insights.autoOpen).toBe(true);
    expect(insights.badge).toBe(1);
  });

  it("garbage counts never produce negative badges", () => {
    const home = deriveOwnerHome({
      pendingOrders: -4,
      soldOutCount: "x",
      newReservations: null,
    });
    expect(home.primaryCards.every((c) => c.badge >= 0)).toBe(true);
    expect(home.groups.every((g) => g.badge >= 0)).toBe(true);
  });
});
