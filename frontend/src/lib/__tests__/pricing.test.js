import { describe, it, expect, vi, afterEach } from "vitest";
import {
  FOUNDING_PRICES,
  PRICING_PLANS,
  fetchPlanPricing,
  formatPlanPrice,
  normalizePlanCode,
  resolvePlanPricing,
} from "../pricing";

describe("pricing — founding tiers 99/149/249", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("defines exactly the three founding tiers", () => {
    expect(PRICING_PLANS.map((p) => p.code)).toEqual(["basic", "growth", "pro"]);
    expect(FOUNDING_PRICES.basic.price_monthly).toBe("99");
    expect(FOUNDING_PRICES.growth.price_monthly).toBe("149");
    expect(FOUNDING_PRICES.pro.price_monthly).toBe("249");
  });

  it("normalizes the legacy internal starter code to basic", () => {
    expect(normalizePlanCode("starter")).toBe("basic");
    expect(normalizePlanCode(" Basic ")).toBe("basic");
    expect(normalizePlanCode("pro")).toBe("pro");
  });

  it("falls back to founding prices when the API is empty/unseeded", () => {
    expect(resolvePlanPricing({}, "basic")).toMatchObject({ price: "99", currency: "MAD", source: "founding" });
    expect(resolvePlanPricing({}, "pro")).toMatchObject({ price: "249", currency: "MAD", source: "founding" });
    expect(resolvePlanPricing(null, "basic").price).toBe("99");
  });

  it("live API price wins over the founding fallback", () => {
    const live = { basic: { price_monthly: "129.00", currency: "MAD", billing_period: "monthly", is_active: true } };
    expect(resolvePlanPricing(live, "basic")).toMatchObject({ price: "129.00", source: "live" });
  });

  it("tolerates a legacy starter-keyed API payload", () => {
    const live = { starter: { price_monthly: "99.00", currency: "MAD", billing_period: "monthly" } };
    expect(resolvePlanPricing(live, "basic").price).toBe("99.00");
  });

  it("priced-but-inactive pro still resolves its price", () => {
    const live = { pro: { price_monthly: "249.00", currency: "MAD", billing_period: "monthly", is_active: false } };
    const resolved = resolvePlanPricing(live, "pro");
    expect(resolved.price).toBe("249.00");
    expect(resolved.isActive).toBe(false);
  });

  it("P2 149 is decided-for-start, never TBD (19 Dec 2026)", () => {
    const live = { growth: { price_monthly: "149.00", currency: "MAD", billing_period: "monthly", price_status: "decided_for_start" } };
    expect(resolvePlanPricing(live, "growth")).toMatchObject({ price: "149.00", priceStatus: "decided_for_start" });
    expect(resolvePlanPricing({}, "basic").priceStatus).toBe("decided");
    expect(resolvePlanPricing({}, "growth")).toMatchObject({ price: "149", priceStatus: "decided_for_start", source: "founding" });
  });

  it("unpriced non-founding tier resolves to null (TBD only there)", () => {
    expect(resolvePlanPricing({}, "unknown-tier").price).toBeNull();
    expect(resolvePlanPricing({}, "unknown-tier").priceStatus).toBe("tbd_placeholder");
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
