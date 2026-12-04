/**
 * Unit tests for CartOrderSummary — the checkout order-summary breakdown extracted
 * from Cart.vue (RISK FE-2). Display only: it renders subtotal / loyalty / delivery-
 * fee / tip / wallet / total rows + the pre-order ETA from parent-computed pricing
 * props. It computes and mutates nothing (no payment, no order placement).
 */
import { describe, it, expect, vi } from "vitest";
import { mount } from "@vue/test-utils";

vi.mock("../../composables/useI18n", () => ({
  useI18n: () => ({
    t: (k, p) => (p ? `${k}:${JSON.stringify(p)}` : k),
  }),
}));
vi.mock("../AppIcon.vue", () => ({
  default: { name: "AppIcon", props: ["name"], template: "<span />" },
}));

import CartOrderSummary from "../CartOrderSummary.vue";

const base = {
  fulfillmentType: "delivery", subtotal: 100, deliveryFeeAmount: 10,
  deliveryFeeIsDistance: false, deliveryDistanceKm: 0, deliveryFeePending: false,
  deliveryOutOfRange: false, loyaltyDiscount: 0, tipAmount: 0, walletApplied: false,
  walletDeduction: 0, grandTotal: 110, checkoutEta: null, formatPrice: (n) => `$${n}`,
};

const mountIt = (props = {}) => mount(CartOrderSummary, { props: { ...base, ...props } });

describe("CartOrderSummary", () => {
  it("shows the subtotal + delivery fee rows for a delivery order with a fee", () => {
    const w = mountIt({ fulfillmentType: "delivery", deliveryFeeAmount: 10, subtotal: 100 });
    expect(w.text()).toContain("cartPage.subtotal");
    expect(w.text()).toContain("$100");
    expect(w.text()).toContain("cartPage.deliveryFee");
    expect(w.text()).toContain("$10");
  });

  it("shows a km hint when the delivery fee is distance-based", () => {
    const w = mountIt({ deliveryFeeAmount: 10, deliveryFeeIsDistance: true, deliveryDistanceKm: 3 });
    expect(w.text()).toContain("3 km");
  });

  it("shows the pending and free delivery-fee states", () => {
    expect(mountIt({ deliveryFeeAmount: 0, deliveryFeePending: true }).text()).toContain("cartPage.deliveryFeeByDistanceShort");
    expect(mountIt({ deliveryFeeAmount: 0, deliveryFeePending: false, deliveryOutOfRange: false }).text()).toContain("cartPage.free");
  });

  it("shows the loyalty discount, tip and wallet rows when present", () => {
    const w = mountIt({ loyaltyDiscount: 15, tipAmount: 8, walletApplied: true, walletDeduction: 20 });
    expect(w.text()).toContain("cartPage.loyaltyDiscount");
    expect(w.text()).toContain("-$15");
    expect(w.text()).toContain("cartPage.tipLabel");
    expect(w.text()).toContain("+$8");
    expect(w.text()).toContain("cartPage.payWithCredits");
    expect(w.text()).toContain("-$20");
  });

  it("always shows the grand total", () => {
    const w = mountIt({ grandTotal: 118 });
    expect(w.text()).toContain("cartPage.total");
    expect(w.text()).toContain("$118");
  });

  it("renders the pre-order ETA (delivery vs pickup) when present and in range", () => {
    expect(mountIt({ checkoutEta: { type: "delivery", min: 30, max: 45 } }).text())
      .toContain('cartPage.etaDelivery:{"min":30,"max":45}');
    expect(mountIt({ checkoutEta: { type: "pickup", min: 15, max: 20 } }).text())
      .toContain('menu.etaReadyIn:{"min":15,"max":20}');
    // hidden when out of range
    expect(mountIt({ checkoutEta: { type: "delivery", min: 30, max: 45 }, deliveryOutOfRange: true }).text())
      .not.toContain("cartPage.etaDelivery");
  });

  it("hides the subtotal + delivery-fee rows for a non-delivery order with no adjustments", () => {
    const w = mountIt({ fulfillmentType: "pickup", deliveryFeeAmount: 0, tipAmount: 0, loyaltyDiscount: 0 });
    expect(w.text()).not.toContain("cartPage.subtotal");
    expect(w.text()).not.toContain("cartPage.deliveryFee");
  });

  // Regression: the subtotal must appear whenever it differs from the grand total
  // so the total reconciles — even for pickup/dine-in where there is no delivery fee.
  it("shows the subtotal for a pickup order when a tip applies", () => {
    const w = mountIt({ fulfillmentType: "pickup", deliveryFeeAmount: 0, tipAmount: 8, subtotal: 100 });
    expect(w.text()).toContain("cartPage.subtotal");
    expect(w.text()).toContain("$100");
    // still no delivery-fee row on a pickup order
    expect(w.text()).not.toContain("cartPage.deliveryFee");
  });

  it("shows the subtotal for a pickup order when a loyalty discount applies", () => {
    const w = mountIt({ fulfillmentType: "pickup", deliveryFeeAmount: 0, loyaltyDiscount: 15, subtotal: 100 });
    expect(w.text()).toContain("cartPage.subtotal");
    expect(w.text()).toContain("cartPage.loyaltyDiscount");
  });

  // Regression: an applied promo code must show a discount line (with its label)
  // so the customer can see what they'll actually pay.
  it("shows the promo discount row with its label when a promo applies", () => {
    const w = mountIt({ promoDiscount: 20, promoLabel: "SAVE20" });
    expect(w.text()).toContain("cartPage.promoDiscount");
    expect(w.text()).toContain("-$20");
    expect(w.text()).toContain("SAVE20");
  });

  it("hides the promo discount row when no promo is applied", () => {
    expect(mountIt({ promoDiscount: 0 }).text()).not.toContain("cartPage.promoDiscount");
  });

  it("shows the subtotal for a pickup order when only a promo applies", () => {
    const w = mountIt({
      fulfillmentType: "pickup", deliveryFeeAmount: 0, tipAmount: 0,
      loyaltyDiscount: 0, promoDiscount: 15, subtotal: 100,
    });
    expect(w.text()).toContain("cartPage.subtotal");
    expect(w.text()).toContain("cartPage.promoDiscount");
  });

  it("does not show the subtotal for a pickup order with a configured flat fee it never charges", () => {
    // deliveryFeeAmount can be non-zero (flat fee configured) even on pickup, but
    // grandTotal ignores it for non-delivery, so subtotal == total → stay hidden.
    const w = mountIt({ fulfillmentType: "pickup", deliveryFeeAmount: 10, tipAmount: 0, loyaltyDiscount: 0 });
    expect(w.text()).not.toContain("cartPage.subtotal");
  });
});


describe("CartOrderSummary — pre-order ETA while closed (R11-03)", () => {
  it("shows the normal ETA when open", () => {
    const w = mountIt({ checkoutEta: { type: "pickup", min: 15, max: 20 }, isOpen: true });
    expect(w.text()).toContain('menu.etaReadyIn:{"min":15,"max":20}');
    expect(w.text()).not.toContain("menu.prepTakes");
  });

  it("hides the ETA while closed for an immediate order", () => {
    const w = mountIt({ checkoutEta: { type: "pickup", min: 15, max: 20 }, isOpen: false, isScheduled: false });
    expect(w.text()).not.toContain("menu.etaReadyIn");
    expect(w.text()).not.toContain("menu.prepTakes");
  });

  it("relabels as prep duration while closed for a scheduled order", () => {
    const w = mountIt({ checkoutEta: { type: "pickup", min: 15, max: 20 }, isOpen: false, isScheduled: true });
    expect(w.text()).toContain('menu.prepTakes:{"min":15,"max":20}');
    expect(w.text()).not.toContain("menu.etaReadyIn");
  });

  it("relabels (not delivery ETA) while closed for a scheduled delivery order", () => {
    const w = mountIt({ checkoutEta: { type: "delivery", min: 30, max: 45 }, isOpen: false, isScheduled: true });
    expect(w.text()).toContain('menu.prepTakes:{"min":30,"max":45}');
    expect(w.text()).not.toContain("cartPage.etaDelivery");
  });

  it("shows the normal delivery ETA for a scheduled order while open", () => {
    const w = mountIt({ checkoutEta: { type: "delivery", min: 30, max: 45 }, isOpen: true, isScheduled: true });
    expect(w.text()).toContain('cartPage.etaDelivery:{"min":30,"max":45}');
    expect(w.text()).not.toContain("menu.prepTakes");
  });
});
