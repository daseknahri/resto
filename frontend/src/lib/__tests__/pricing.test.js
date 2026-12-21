import { describe, it, expect, vi, afterEach } from "vitest";
import {
  PRICING_PLANS,
  fetchPlanPricing,
  formatPlanPrice,
  normalizePlanCode,
  resolvePlanPricing,
} from "../pricing";

const liveRow = (price, isActive = true, extra = {}) => ({
  price_monthly: price,
  currency: "MAD",
  billing_period: "monthly",
  is_active: isActive,
  ...extra,
});

describe("pricing — sellable = active + priced, no founding fallback (P0-3)", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("defines exactly the three tiers", () => {
    expect(PRICING_PLANS.map((p) => p.code)).toEqual(["basic", "growth", "pro"]);
  });

  it("normalizes the legacy internal starter code to basic", () => {
    expect(normalizePlanCode("starter")).toBe("basic");
    expect(normalizePlanCode(" Basic ")).toBe("basic");
    expect(normalizePlanCode("pro")).toBe("pro");
  });

  it("no live row = not sellable, no founding price invented", () => {
    for (const code of ["basic", "growth", "pro"]) {
      const resolved = resolvePlanPricing({}, code);
      expect(resolved.price).toBeNull();
      expect(resolved.isSellable).toBe(false);
      expect(resolved.notSellableReason).toBe("plan_unavailable");
    }
    expect(resolvePlanPricing(null, "basic").price).toBeNull();
  });

  it("live active priced tier is sellable at the live price", () => {
    const live = { basic: liveRow("129.00") };
    expect(resolvePlanPricing(live, "basic")).toMatchObject({
      price: "129.00",
      source: "live",
      isActive: true,
      isSellable: true,
      notSellableReason: null,
    });
  });

  it("tolerates a legacy starter-keyed API payload", () => {
    const live = { starter: liveRow("99.00") };
    expect(resolvePlanPricing(live, "basic").price).toBe("99.00");
    expect(resolvePlanPricing(live, "basic").isSellable).toBe(true);
  });

  it("priced-but-inactive pro shows its price but is not sellable", () => {
    const live = { pro: liveRow("249.00", false) };
    const resolved = resolvePlanPricing(live, "pro");
    expect(resolved.price).toBe("249.00");
    expect(resolved.isActive).toBe(false);
    expect(resolved.isSellable).toBe(false);
    expect(resolved.notSellableReason).toBe("plan_inactive");
  });

  it("null/zero price = not sellable, never the founding price", () => {
    for (const price of [null, undefined, "", "0.00", "-5"]) {
      const resolved = resolvePlanPricing({ growth: liveRow(price) }, "growth");
      expect(resolved.price).toBeNull();
      expect(resolved.isSellable).toBe(false);
      expect(resolved.notSellableReason).toBe("plan_unpriced");
    }
  });

  it("P2 149 is decided-for-start, never TBD (19 Dec 2026)", () => {
    const live = { growth: liveRow("149.00", true, { price_status: "decided_for_start" }) };
    expect(resolvePlanPricing(live, "growth")).toMatchObject({
      price: "149.00",
      priceStatus: "decided_for_start",
      isSellable: true,
    });
  });

  it("formats whole MAD without decimals", () => {
    expect(formatPlanPrice("99.00")).toBe("99");
    expect(formatPlanPrice("249")).toBe("249");
    expect(formatPlanPrice("99.50")).toBe("99.50");
    expect(formatPlanPrice(null)).toBeNull();
  });

  it("fetchPlanPricing externalizes codes and survives network failure", async () => {
    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve({
      ok: true,
      json: () => Promise.resolve([
        { code: "starter", price_monthly: "99.00", currency: "MAD", billing_period: "monthly", is_active: true },
        { code: "pro", price_monthly: "249.00", currency: "MAD", billing_period: "monthly", is_active: false },
      ]),
    })));
    const map = await fetchPlanPricing();
    expect(Object.keys(map).sort()).toEqual(["basic", "pro"]);

    vi.stubGlobal("fetch", vi.fn(() => Promise.reject(new Error("down"))));
    expect(await fetchPlanPricing()).toEqual({});
  });
});
