// Magic Stic R1 pilot-blocker round (25 Dec 2026), base heavy40-int dfa4e7cb.
// Red first: CustomerAccount + CustomerAccountOrders called
// customerStatusKey(status) without the order's business_type, so a shop
// (Magic Stic) customer read "Preparing" in the account lists instead of
// the existing shop "Packing" label (heavy40-C residual).
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { customerStatusKey } from "../orderStatusMeta";

const src = (rel) => readFileSync(new URL(rel, import.meta.url), "utf8");

describe("Magic R1 account-list shop vocab", () => {
  it("shop preparing reads Packing, restaurant unchanged", () => {
    expect(customerStatusKey("preparing", "other")).toBe("ownerOrders.statusPacking");
    expect(customerStatusKey("preparing", "retail")).toBe("ownerOrders.statusPacking");
    expect(customerStatusKey("preparing", "restaurant")).toBe("orderStatus.statusPreparing");
    expect(customerStatusKey("preparing", "")).toBe("orderStatus.statusPreparing");
    expect(customerStatusKey("confirmed", "other")).toBe("orderStatus.statusConfirmed");
  });

  it("account lists pass per-order business_type", () => {
    const account = src("../../pages/CustomerAccount.vue");
    const orders = src("../../components/CustomerAccountOrders.vue");
    expect(account).toContain("customerStatusKey(s, businessType)");
    expect(account).toContain("statusLabel(order.status, order.business_type)");
    expect(account).toContain("statusLabel(ord.status, ord.business_type)");
    expect(orders).toContain("customerStatusKey(s, businessType)");
    expect(orders).toContain("mktOrderStatus(o.status, o.business_type)");
    expect(orders).toContain("statusLabel(order.status, order.business_type)");
    expect(orders).toContain("mktOrderStatus(step, order.business_type)");
  });
});
