import { describe, it, expect } from "vitest";
import { resolvePlanPricing } from "../pricing";

// Fresh: BE plan_not_sellable_reason also refuses EUR / non-monthly
// tiers and /api/public/plans/ already sends is_sellable +
// not_sellable_reason, but resolvePlanPricing recomputed sellability
// from active+priced only -- an EUR/annual tier showed a live CTA on
// Home/LeadCapture and signup then refused it.
describe("harden23-a pricing sellability mirrors backend", () => {
  it("EUR tier is not sellable even when active and priced", () => {
    const live = { basic: { price_monthly: "99.00", currency: "EUR",
      billing_period: "monthly", is_active: true,
      is_sellable: false, not_sellable_reason: "plan_currency_unsupported" } };
    const r = resolvePlanPricing(live, "basic");
    expect(r.isSellable).toBe(false);
    expect(r.notSellableReason).toBe("plan_currency_unsupported");
  });

  it("annual tier is not sellable (legacy payload without is_sellable)", () => {
    const live = { growth: { price_monthly: "149.00", currency: "MAD",
      billing_period: "annually", is_active: true } };
    const r = resolvePlanPricing(live, "growth");
    expect(r.isSellable).toBe(false);
    expect(r.notSellableReason).toBe("plan_period_unsupported");
  });

  it("MAD monthly active priced tier stays sellable", () => {
    const live = { basic: { price_monthly: "99.00", currency: "MAD",
      billing_period: "monthly", is_active: true,
      is_sellable: true, not_sellable_reason: null } };
    expect(resolvePlanPricing(live, "basic").isSellable).toBe(true);
  });
});
