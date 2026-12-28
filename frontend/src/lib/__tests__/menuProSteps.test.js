import { describe, it, expect } from "vitest";
import { MENU_PRO_STEPS } from "../menuProSteps";

// Mirror of router/index.js MENU_ONLY_BLOCKED_ROUTES names as paths: a Menu
// Pro step must never deep-link a P1 owner into a blocked POS surface.
const BLOCKED_PATHS = [
  "/owner/orders",
  "/owner/analytics",
  "/owner/tables",
  "/owner/reservations",
  "/owner/notifications",
  "/owner/staff",
  "/owner/ratings",
  "/owner/kitchen",
  "/owner/promotions",
  "/owner/loyalty",
  "/owner/wallet",
  "/owner/customers",
  "/owner/z-report",
];

describe("MENU_PRO_STEPS", () => {
  it("walks products -> design -> about/whatsapp -> publish -> share -> first orders", () => {
    expect(MENU_PRO_STEPS.map((s) => s.key)).toEqual([
      "products",
      "design",
      "aboutWhatsapp",
      "publish",
      "share",
      "firstOrders",
    ]);
  });

  it("deep-links only to existing owner editors / public preview", () => {
    expect(MENU_PRO_STEPS.map((s) => s.to)).toEqual([
      "/owner/menu-builder?tab=dishes",
      "/owner/profile?tab=theme",
      "/owner/profile",
      "/owner/profile?tab=publish",
      "/browse",
      "/owner/menu-analytics",
    ]);
  });

  it("never links into a menu-only blocked or wallet surface", () => {
    for (const step of MENU_PRO_STEPS) {
      const path = step.to.split("?")[0];
      expect(BLOCKED_PATHS).not.toContain(path);
      expect(path).not.toContain("wallet");
    }
  });

  it("marks only the public preview as external (new tab)", () => {
    expect(MENU_PRO_STEPS.filter((s) => s.external).map((s) => s.key)).toEqual([
      "share",
    ]);
  });
});
