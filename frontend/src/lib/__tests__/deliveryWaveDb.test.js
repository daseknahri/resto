import { describe, it, expect } from "vitest";
import {
  amountDue, cashCloseState, changeDue, isFeatureUnavailable, nextPollMs,
  noShowEvidence, normalizeDriverCandidates, sessionExpiryRedirect, whatsappLink,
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
    const job = { status: "arrived", arrived_at: arrived, driver_payout: "18",
      no_show: { wait_seconds: 600, contact_attempts: 1, payout_if_declared: "12" } };
    let ev = noShowEvidence(job);
    expect(ev.waitElapsed).toBe(true);
    expect(ev.eligible).toBe(false);
    expect(ev.payout).toBe(12);
    ev = noShowEvidence(job, { localAttempts: 2 });
    expect(ev.eligible).toBe(true);
    // Not arrived -> never eligible, however long.
    expect(noShowEvidence({ status: "picked_up" }).eligible).toBe(false);
    // Wait not elapsed.
    const fresh = { ...job, arrived_at: new Date().toISOString(),
      no_show: { wait_seconds: 600, contact_attempts: 5 } };
    expect(noShowEvidence(fresh).eligible).toBe(false);
  });

  it("whatsapp prefers payload URL, falls back to wa.me from phone", () => {
    expect(whatsappLink({ whatsapp_customer_url: "https://wa.me/2126" }, "customer"))
      .toBe("https://wa.me/2126");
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
    const rows = normalizeDriverCandidates({ candidates: [
      { driver_id: 2, name: "Off", is_online: false, distance_km: 1 },
      { id: 1, name: "On", online: true, distance_km: 3, cash_held: "200", rating: 4.8 },
    ] });
    expect(rows[0].id).toBe(1);
    expect(rows[0].cashHeld).toBe(200);
    expect(isFeatureUnavailable({ response: { status: 404 } })).toBe(true);
    expect(isFeatureUnavailable({ response: { status: 500 } })).toBe(false);
  });

  it("driver session expiry goes to phone OTP with return path", () => {
    expect(sessionExpiryRedirect("/driver", "?x=1"))
      .toBe("/account?next=%2Fdriver%3Fx%3D1&expired=1&auth=phone");
    expect(sessionExpiryRedirect("/owner/orders")).toContain("/signin?");
  });
});
