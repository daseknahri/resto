/**
 * P0 truth (31 Dec 2026): the OwnerOrders today fallback must derive
 * count/revenue from billable statuses only, matching the dashboard
 * aggregate (backend menu.commission.COMMISSIONABLE_STATUSES).
 */
import { describe, it, expect } from "vitest";
import { BILLABLE_ORDER_STATUSES, billableOrderTotals } from "../orderRevenue";

describe("orderRevenue billable totals", () => {
  it("pins the backend billable status list", () => {
    expect([...BILLABLE_ORDER_STATUSES]).toEqual([
      "confirmed",
      "preparing",
      "ready",
      "out_for_delivery",
      "completed",
    ]);
  });

  it("completed 100 + pending 50 + cancelled 70 -> revenue 100, count 1", () => {
    const orders = [
      { status: "completed", total: "100.00" },
      { status: "pending", total: "50.00" },
      { status: "cancelled", total: "70.00" },
    ];
    expect(billableOrderTotals(orders)).toEqual({ count: 1, revenue: 100 });
  });

  it("scheduled is not billable; in-flight billable statuses count", () => {
    const orders = [
      { status: "scheduled", total: 40 },
      { status: "confirmed", total: 10 },
      { status: "preparing", total: 20 },
      { status: "ready", total: 30 },
      { status: "out_for_delivery", total: 40 },
    ];
    expect(billableOrderTotals(orders)).toEqual({ count: 4, revenue: 100 });
  });

  it("empty / malformed input is zero, never NaN", () => {
    expect(billableOrderTotals([])).toEqual({ count: 0, revenue: 0 });
    expect(billableOrderTotals(null)).toEqual({ count: 0, revenue: 0 });
    expect(billableOrderTotals([{ status: "completed", total: "x" }])).toEqual({
      count: 1,
      revenue: 0,
    });
  });
});
