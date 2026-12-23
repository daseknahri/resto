import { describe, it, expect, vi } from "vitest";
import { mount } from "@vue/test-utils";

vi.mock("../../composables/useI18n", () => ({
  useI18n: () => ({ t: (k, p) => (p ? `${k}:${JSON.stringify(p)}` : k) }),
}));
vi.mock("../AppIcon.vue", () => ({
  default: { name: "AppIcon", props: ["name"], template: "<span />" },
}));

import DriverJobActionsPanel from "../DriverJobActionsPanel.vue";

const job = (o = {}) => ({
  id: 7, status: "assigned", driver_payout: "18.00",
  customer_phone: "0612345678", restaurant_phone: "+212611111111", ...o,
});
const mountIt = (props = {}) => mount(DriverJobActionsPanel, {
  props: { job: job(), fmtMoney: (v) => `${v} MAD`, ...props },
});

describe("DriverJobActionsPanel", () => {
  it("call + WhatsApp always visible for customer and restaurant, taps emit contact", async () => {
    const w = mountIt();
    expect(w.find('a[href="tel:0612345678"]').exists()).toBe(true);
    expect(w.find('a[href="https://wa.me/212612345678"]').exists()).toBe(true);
    await w.find('a[href="https://wa.me/212612345678"]').trigger("click");
    expect(w.emitted("contact")[0]).toEqual([{ channel: "whatsapp", target: "customer" }]);
  });

  it("release is pre-pickup, confirm + optional reason", async () => {
    const w = mountIt();
    await w.findAll("button").find((b) => b.text() === "driver.releaseCta").trigger("click");
    await w.findAll("button").find((b) => b.text() === "driver.releaseConfirmCta").trigger("click");
    expect(w.emitted("release")[0]).toEqual([{ reason: "" }]);
    expect(mountIt({ job: job({ status: "picked_up" }) }).text()).not.toContain("driver.releaseCta");
  });

  it("arrived button post-pickup; no-show locked until evidence met, payout shown", async () => {
    const w = mountIt({ job: job({ status: "picked_up" }) });
    await w.findAll("button").find((b) => b.text() === "driver.arrivedCta").trigger("click");
    expect(w.emitted("arrived")).toBeTruthy();

    const arrivedAt = new Date(Date.now() - 11 * 60000).toISOString();
    const locked = mountIt({ job: job({ status: "arrived_at_customer",
      arrived_at_customer_at: arrivedAt, contact_attempts_count: 0,
      noshow: { wait_required_seconds: 600, contact_attempts: 0, payout: "12.00" } }) });
    const btn = locked.findAll("button").find((b) => b.text() === "driver.noShowDeclare");
    expect(btn.attributes("disabled")).toBeDefined();
    expect(locked.text()).toContain("driver.noShowPayout");

    const ready = mountIt({
      job: job({ status: "arrived_at_customer", arrived_at_customer_at: arrivedAt,
        contact_attempts_count: 2,
        noshow: { wait_required_seconds: 600, contact_attempts: 2, payout: "12.00" } }),
    });
    const btn2 = ready.findAll("button").find((b) => b.text() === "driver.noShowDeclare");
    expect(btn2.attributes("disabled")).toBeUndefined();
    await btn2.trigger("click");
    expect(ready.emitted("noShow")).toBeTruthy();
  });

  it("return needs a reason; returning shows confirm-returned + return pay", async () => {
    const w = mountIt({ job: job({ status: "picked_up", return_payout_amount: "9.00" }) });
    expect(w.text()).toContain("driver.returnPayout");
    await w.findAll("button").find((b) => b.text() === "driver.returnCta").trigger("click");
    const confirm = w.findAll("button").find((b) => b.text() === "driver.returnConfirmCta");
    expect(confirm.attributes("disabled")).toBeDefined();
    await w.find("input").setValue("customer refused");
    await confirm.trigger("click");
    expect(w.emitted("returnJob")[0]).toEqual([{ reason: "customer refused" }]);

    const returning = mountIt({ job: job({ status: "returning" }) });
    await returning.findAll("button")
      .find((b) => b.text() === "driver.returnedConfirmCta").trigger("click");
    expect(returning.emitted("returnConfirm")).toBeTruthy();
  });

  it("handover code entry only at restaurant when required, 6 digits", async () => {
    expect(mountIt({ job: job({ status: "at_restaurant" }) })
      .find("#handover-code-input").exists()).toBe(false);
    const w = mountIt({ job: job({ status: "at_restaurant", pickup_code_required: true }) });
    await w.find("#handover-code-input").setValue("123456");
    await w.findAll("button").find((b) => b.text() === "driver.handoverCodeCta").trigger("click");
    expect(w.emitted("handover")[0]).toEqual([{ code: "123456", overrideReason: "" }]);
  });

  it("min-payout badge from BE payout_topup_amount/effective; BE whatsapp URLs", () => {
    const w = mountIt({ job: job({ driver_payout: "4.00",
      driver_payout_effective: "10.00", payout_topup_amount: "6.00",
      customer_whatsapp_url: "https://wa.me/212600000001",
      restaurant_whatsapp_url: "https://wa.me/212600000002" }) });
    expect(w.text()).toContain("driver.minPayoutApplied");
    expect(w.text()).toContain("10.00 MAD");
    expect(w.find('a[href="https://wa.me/212600000001"]').exists()).toBe(true);
    expect(w.find('a[href="https://wa.me/212600000002"]').exists()).toBe(true);
    expect(mountIt().text()).not.toContain("driver.minPayoutApplied");
  });
});
