// next142 confirm-card facts: address/note/collect lines render,
// call/WhatsApp taps log contact outcomes, note rides no-answer.
import { describe, expect, it, vi, beforeEach } from "vitest";
import { mount, flushPromises } from "@vue/test-utils";
import { setActivePinia, createPinia } from "pinia";

const apiGet = vi.fn();
const apiPost = vi.fn();
const apiPatch = vi.fn();
vi.mock("../../lib/api", () => ({
  default: {
    get: (...a) => apiGet(...a),
    post: (...a) => apiPost(...a),
    patch: (...a) => apiPatch(...a),
  },
}));
vi.mock("../../composables/useI18n", () => ({
  useI18n: () => ({
    t: (k, p = {}) => `${k}${p.amount ? `:${p.amount}` : ""}${p.n !== undefined ? `:${p.n}` : ""}`,
    formatPrice: (n) => `${Number(n || 0).toFixed(2)} MAD`,
    formatDateTime: (v) => String(v),
    currentLocale: { value: "fr" },
  }),
}));

import ConfirmCentre from "../ConfirmCentre.vue";

const header = { waiting_total: 1, waiting_due: 1, waiting_snoozed: 0 };
const order = {
  id: 9, order_number: "CC-9", status: "pending", age_seconds: 300,
  customer_name: "Omar", customer_phone: "0612345678",
  items_summary: [{ name: "Pizza", qty: "2", selling_mode: "fixed" }],
  total: "135.00", quote: false, quote_price: null,
  attempt_count: 0, next_callback_at: null,
  is_new_customer: false, prior_orders_count: 2, prior_cancelled_count: 0,
  delivery_quarter: "Centre", delivery_address: "Rue 12",
  delivery_landmark: "pharmacie", delivery_instructions: "2e etage",
  delivery_fee: "15.00", wallet_amount_paid: "35.00",
  amount_to_collect: "100.00", customer_note: "Sans piment",
  payment_status: "unpaid", fulfillment_type: "delivery",
};
const metrics = {
  confirmed_n: 0, decided_n: 0, confirmation_rate: null,
  rate_sample_floor_met: false, avg_confirm_seconds: null,
  confirm_time_sample_n: 0, header,
};

describe("ConfirmCentre facts next142", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    apiGet.mockImplementation((url) => Promise.resolve({
      data: url.includes("metrics") ? metrics : { header, results: [order] },
    }));
    apiPost.mockResolvedValue({
      data: { header, order: { next_callback_at: null } },
    });
    apiPatch.mockResolvedValue({ data: {} });
    setActivePinia(createPinia());
  });

  it("renders address one-liner, customer note and collect line", async () => {
    const w = mount(ConfirmCentre);
    await flushPromises();
    expect(w.text()).toContain("Centre");
    expect(w.text()).toContain("Rue 12");
    expect(w.text()).toContain("Sans piment");
    const collect = w.find('[data-testid="collect-line"]');
    expect(collect.exists()).toBe(true);
    expect(collect.text()).toContain("confirmCentre.collect:100.00 MAD");
    expect(collect.text()).toContain("confirmCentre.inclDeliveryFee:15.00 MAD");
    expect(collect.text()).toContain("confirmCentre.alreadyPaidPart:35.00 MAD");
  });

  it("paid order shows alreadyPaid, no collect amount", async () => {
    apiGet.mockImplementation((url) => Promise.resolve({
      data: url.includes("metrics")
        ? metrics
        : { header, results: [{ ...order, amount_to_collect: "0.00",
            wallet_amount_paid: "0.00", payment_status: "paid" }] },
    }));
    const w = mount(ConfirmCentre);
    await flushPromises();
    expect(w.find('[data-testid="collect-line"]').text())
      .toContain("confirmCentre.alreadyPaid");
  });

  it("call and WhatsApp taps log contact outcomes", async () => {
    const w = mount(ConfirmCentre);
    await flushPromises();
    const call = w.findAll("a")
      .find((a) => a.attributes("href")?.startsWith("tel:"));
    await call.trigger("click");
    const wa = w.findAll("a").find((a) => a.text() === "WhatsApp");
    await wa.trigger("click");
    await flushPromises();
    expect(apiPost).toHaveBeenCalledWith(
      "/owner/orders/9/confirmation-attempts/",
      expect.objectContaining({ outcome: "call_started", channel: "call" }));
    expect(apiPost).toHaveBeenCalledWith(
      "/owner/orders/9/confirmation-attempts/",
      expect.objectContaining({ outcome: "whatsapp_opened", channel: "whatsapp" }));
  });

  it("note input rides the no-answer attempt", async () => {
    const w = mount(ConfirmCentre);
    await flushPromises();
    const menuBtn = w.findAll("button")
      .find((b) => b.text().includes("confirmCentre.noAnswer"));
    await menuBtn.trigger("click");
    const input = w.find('[data-testid="attempt-note-input"]');
    expect(input.exists()).toBe(true);
    await input.setValue("sonne occupe");
    const snoozeBtn = w.findAll("button")
      .find((b) => b.text() === "confirmCentre.snooze_1h");
    await snoozeBtn.trigger("click");
    await flushPromises();
    expect(apiPost).toHaveBeenCalledWith(
      "/owner/orders/9/confirmation-attempts/",
      expect.objectContaining({
        outcome: "no_answer", snooze: "1h", note: "sonne occupe" }));
  });
});
