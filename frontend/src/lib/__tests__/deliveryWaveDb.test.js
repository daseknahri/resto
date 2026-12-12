import { describe, it, expect } from "vitest";
import {
  amountDue, cashCloseState, changeDue, handoverRequired, isArrived,
  isAssignableJob, isFeatureUnavailable, isPostPickup, nextPollMs,
  noShowEvidence, normalizeDriverCandidates, payoutTopup, returnPayout,
  sessionExpiryRedirect, whatsappLink,
} from "../deliveryWaveDb";

describe("deliveryWaveDb", () => {
  it("amount due prefers explicit amount_due over order total", () => {
    expect(amountDue({ collect_cash: true, order_total: "120", amount_due: "45.5" })).toBe(45.5);
    expect(amountDue({ collect_cash: true, order_total: "120" })).toBe(120);
    expect(amountDue({ collect_cash: false, order_total: "120" })).toBe(0);
  });

  it("change + explicit cash states", () => {
    expect(changeDue("200", 137)).toBe(63);
    expect(changeDue("", 10)).toBeNull();
    expect(cashCloseState("50", 50)).toBe("full");
    expect(cashCloseState("20", 50)).toBe("partial");
    expect(cashCloseState("0", 50)).toBe("refused");
    expect(cashCloseState("", 50)).toBeNull();
  });

  it("no-show needs arrived + wait + 2 attempts, payout shown", () => {
    const arrived = new Date(Date.now() - 11 * 60000).toISOString();
    const job = { status: "arrived_at_customer", arrived_at_customer_at: arrived,
      driver_payout: "18", contact_attempts_count: 1, noshow_wait_minutes: 10,
      noshow: { eligible: false, reasons: ["contact_attempts_missing"],
        wait_required_seconds: 600, wait_elapsed_seconds: 660,
        wait_remaining_seconds: 0, contact_attempts: 1,
        contact_attempts_required: 2, payout: "12.00", payout_rule: "fee_only",
        eligible_at: new Date(Date.now() - 60000).toISOString() } };
    let ev = noShowEvidence(job);
    expect(ev.waitElapsed).toBe(true);
    expect(ev.eligible).toBe(false);
    expect(ev.payout).toBe(12);
    ev = noShowEvidence(job, { localAttempts: 2 });
    expect(ev.eligible).toBe(true);
    // Not arrived -> never eligible, however long.
    expect(noShowEvidence({ status: "picked_up" }).eligible).toBe(false);
    // Wait not elapsed.
    const fresh = { ...job, arrived_at_customer_at: new Date().toISOString(),
      noshow: { wait_required_seconds: 600, contact_attempts: 5,
        eligible_at: new Date(Date.now() + 600000).toISOString() } };
    expect(noShowEvidence(fresh).eligible).toBe(false);
  });

  it("whatsapp prefers payload URL, falls back to wa.me from phone", () => {
    expect(whatsappLink({ customer_whatsapp_url: "https://wa.me/2126" }, "customer"))
      .toBe("https://wa.me/2126");
    expect(whatsappLink({ restaurant_whatsapp_url: "https://wa.me/2127" }, "restaurant"))
      .toBe("https://wa.me/2127");
    expect(whatsappLink({ customer_phone: "0612345678" }, "customer"))
      .toBe("https://wa.me/212612345678");
    expect(whatsappLink({}, "customer")).toBe("");
  });

  it("poll cadence: WS idle 60s, hidden idle paused, errors back off", () => {
    expect(nextPollMs({ wsConnected: true })).toBe(60000);
    expect(nextPollMs({})).toBe(15000);
    expect(nextPollMs({ active: true })).toBe(5000);
    expect(nextPollMs({ hidden: true })).toBeNull();
    expect(nextPollMs({ hidden: true, active: true })).toBe(30000);
    expect(nextPollMs({ failCount: 2 })).toBe(60000);
  });

  it("candidates normalize + sort online first; 404/409 unavailable", () => {
    // Owner shape: GET /owner/drivers/ {drivers:[...assignable flags]}
    const rows = normalizeDriverCandidates({ drivers: [
      { id: 2, name: "Off", is_driver_online: false, gps_fresh: false,
        has_active_job: false, cash_at_cap: false, assignable: false },
      { id: 1, name: "On", is_driver_online: true, gps_fresh: true,
        has_active_job: false, cash_at_cap: true, assignable: true,
        driver_vehicle: "moto" },
    ] });
    expect(rows[0].id).toBe(1);
    expect(rows[0].cashAtCap).toBe(true);
    expect(rows[0].vehicle).toBe("moto");
    expect(rows[1].assignable).toBe(false);
    // Admin shape: GET /admin/drivers/ {results:[...]} unapproved filtered.
    const admin = normalizeDriverCandidates({ results: [
      { id: 3, name: "No", approved: false, is_online: true },
      { id: 4, name: "Yes", approved: true, is_online: true, avg_rating: 4.8 },
    ] });
    expect(admin.map((r) => r.id)).toEqual([4]);
    expect(admin[0].rating).toBe(4.8);
    expect(isFeatureUnavailable({ response: { status: 404 } })).toBe(true);
    expect(isFeatureUnavailable({ response: { status: 500 } })).toBe(false);
  });

  it("driver session expiry goes to phone OTP with return path", () => {
    expect(sessionExpiryRedirect("/driver", "?x=1"))
      .toBe("/account?next=%2Fdriver%3Fx%3D1&expired=1&auth=phone");
    expect(sessionExpiryRedirect("/owner/orders")).toContain("/signin?");
  });
});

describe("deliveryWaveDb BE contract (integration)", () => {
  it("BE statuses/timestamps drive arrived/post-pickup/assignable", () => {
    const job = { status: "arrived_at_customer",
      arrived_at_customer_at: new Date().toISOString() };
    expect(isArrived(job)).toBe(true);
    expect(isPostPickup(job)).toBe(true);
    expect(isAssignableJob({ status: "searching" })).toBe(true);
    expect(isAssignableJob({ status: "picked_up" })).toBe(false);
    expect(isAssignableJob({ status: "arrived_at_customer" })).toBe(false);
  });

  it("pickup_code_required + payout previews read BE field names", () => {
    expect(handoverRequired({ pickup_code_required: true })).toBe(true);
    expect(handoverRequired({ pickup_code_required: false })).toBe(false);
    expect(payoutTopup({ payout_topup_amount: "6.00" })).toBe(6);
    expect(returnPayout({ return_payout_amount: "5.00" })).toBe(5);
    expect(returnPayout({})).toBeNull();
  });
});
