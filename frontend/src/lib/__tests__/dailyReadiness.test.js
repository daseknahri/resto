import { describe, it, expect } from "vitest";
import {
  zReportExtras,
  earningsBreakdown,
  openState,
  offerAmounts,
  exceptionAge,
  isStaleTimestamp,
  TABLE_CONTEXT_TTL_MS,
} from "../dailyReadiness";

describe("zReportExtras", () => {
  it("splits till cash from driver-held COD and reads commission/unresolved", () => {
    const x = zReportExtras({
      collected: { cash: "500.00", wallet: "85.00", card: "120.00", total: "705.00" },
      driver_cash: {
        held_total: "140.00",
        held_by_driver: [
          { driver_id: 2, driver_name: "B", amount: "40.00" },
          { driver_id: 1, driver_name: "A", amount: "100.00" },
        ],
        handins_today_total: "200.00",
        handins_today_count: 2,
        pending_handins_total: "60.00",
        pending_handins_count: 1,
        cashouts_today_total: "50.00",
        cashouts_today_count: 1,
      },
      commission: { owed_total: "75.50", accrued_today_total: "12.00" },
      unresolved: { returned: 1, frozen: 2, failed: 3 },
    });
    expect(x.card).toBe(120);
    expect(x.tillCash).toBe(360);
    expect(x.heldByDriver.map((d) => d.driverName)).toEqual(["A", "B"]);
    expect(x.handinsTodayTotal).toBe(200);
    expect(x.commissionOwed).toBe(75.5);
    expect(x.unresolvedFrozen).toBe(2);
    expect(x.hasDriverCash).toBe(true);
  });

  it("absent backend fields degrade to nulls, not invented zeros", () => {
    const x = zReportExtras({ collected: { cash: "10.00" } });
    expect(x.card).toBeNull();
    expect(x.heldTotal).toBeNull();
    expect(x.tillCash).toBeNull();
    expect(x.hasCommission).toBe(false);
    expect(zReportExtras(null)).toBeNull();
  });
});

describe("earningsBreakdown", () => {
  it("includes return/no-show + tips in today and nets cash-out of held COD", () => {
    const b = earningsBreakdown(
      {
        earned_today: "95.00",
        return_no_show_today: "20.00",
        tips_today: "15.00",
        available: "300.00",
        cashout_min: "100.00",
      },
      250,
    );
    expect(b.deliveredToday).toBe(60);
    expect(b.netCashoutMax).toBe(50);
    expect(b.cashoutReducedByHeld).toBe(true);
    expect(b.cashoutBlockedByHeld).toBe(true);
  });

  it("no held cash = full available cashable", () => {
    const b = earningsBreakdown({ earned_today: "10", available: "150", cashout_min: "100" }, 0);
    expect(b.netCashoutMax).toBe(150);
    expect(b.cashoutBlockedByHeld).toBe(false);
    expect(b.hasBreakdown).toBe(false);
  });
});

describe("openState", () => {
  const now = Date.parse("2026-12-13T12:00:00Z");
  it("hours-closed beats manual open", () => {
    const s = openState({ is_open: true, is_open_now: false }, now);
    expect(s.isOpenNow).toBe(false);
    expect(s.manualOpen).toBe(true);
    expect(s.reason).toBe("hours");
  });
  it("busy pause shows paused even when server says open", () => {
    const s = openState(
      { is_open: true, is_open_now: true, orders_paused_until: "2026-12-13T12:30:00Z" },
      now,
    );
    expect(s.isOpenNow).toBe(false);
    expect(s.reason).toBe("paused");
  });
  it("manual closed + expired pause", () => {
    expect(openState({ is_open: false }, now).reason).toBe("manual");
    const s = openState(
      { is_open: true, is_open_now: true, orders_paused_until: "2026-12-13T11:00:00Z" },
      now,
    );
    expect(s.isOpenNow).toBe(true);
  });
});

describe("offerAmounts", () => {
  it("net COD due + effective payout win over gross/raw", () => {
    const a = offerAmounts({
      amount_due: "80.00",
      order_total: "120.00",
      driver_payout: "8.00",
      driver_payout_effective: "10.00",
      tip_amount: "5.00",
    });
    expect(a).toEqual({ amountDue: 80, effectivePayout: 10, tip: 5 });
  });
  it("falls back to total minus paid and floors payout at min", () => {
    const a = offerAmounts({ order_total: "100", amount_paid: "30", driver_payout: "8", min_payout: "10" });
    expect(a.amountDue).toBe(70);
    expect(a.effectivePayout).toBe(10);
  });
});

describe("exceptionAge + TTL", () => {
  const now = Date.parse("2026-12-13T12:00:00Z");
  it("escalates frozen/returned age", () => {
    expect(exceptionAge({ frozen_at: "2026-12-13T11:50:00Z" }, now).level).toBe("fresh");
    expect(exceptionAge({ returned_at: "2026-12-13T11:00:00Z" }, now).level).toBe("warn");
    expect(exceptionAge({ frozen_at: "2026-12-13T08:00:00Z" }, now).level).toBe("critical");
    expect(exceptionAge({}, now).minutes).toBeNull();
  });
  it("unknown-age table context is stale; fresh is not", () => {
    expect(isStaleTimestamp(null, TABLE_CONTEXT_TTL_MS, now)).toBe(true);
    expect(isStaleTimestamp(now - 60_000, TABLE_CONTEXT_TTL_MS, now)).toBe(false);
    expect(isStaleTimestamp(now - TABLE_CONTEXT_TTL_MS - 1, TABLE_CONTEXT_TTL_MS, now)).toBe(true);
  });
});
