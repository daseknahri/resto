// Confirm centre v1 (29 Dec 2026): queue card truth (quote never
// 0.00, new-customer badge), snooze menu posts the right payload,
// metrics percentage hidden under the sample floor, no wallet UI.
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
    t: (k, p = {}) => `${k}${p.n !== undefined ? `:${p.n}` : ""}`,
    formatPrice: (n) => `${Number(n || 0).toFixed(2)} MAD`,
    formatDateTime: (v) => String(v),
    currentLocale: { value: "fr" },
  }),
}));

import ConfirmCentre from "../ConfirmCentre.vue";

const header = { waiting_total: 2, waiting_due: 1, waiting_snoozed: 1 };
const quoteOrder = {
  id: 7, order_number: "CC-7", status: "pending", age_seconds: 600,
  customer_name: "Sara", customer_phone: "0612345678",
  items_summary: [{ name: "Nettoyage", qty: "1", selling_mode: "quote" }],
  total: null, quote: true, quote_price: null, attempt_count: 0, next_callback_at: null,
  is_new_customer: true, prior_orders_count: 0, prior_cancelled_count: 0,
};
const metrics = {
  confirmed_n: 3, decided_n: 4, confirmation_rate: 0.75,
  rate_sample_floor_met: false, avg_confirm_seconds: 900,
  confirm_time_sample_n: 3, header,
};

function mockApi() {
  apiGet.mockImplementation((url) => Promise.resolve({
    data: url.includes("metrics")
      ? metrics
      : { header, results: [quoteOrder] },
  }));
  apiPost.mockResolvedValue({ data: { header, order: { next_callback_at: "2026-12-29T12:00:00Z" } } });
  apiPatch.mockResolvedValue({ data: {} });
}

describe("ConfirmCentre", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockApi();
    setActivePinia(createPinia());
  });

  it("quote card shows Sur-devis key, never 0.00, new-customer badge", async () => {
    const w = mount(ConfirmCentre);
    await flushPromises();
    expect(w.text()).toContain("confirmCentre.quote");
    expect(w.text()).not.toContain("0.00");
    expect(w.text()).toContain("confirmCentre.newCustomer");
    expect(w.emitted("due-count")?.at(-1)).toEqual([1]);
  });

  it("metrics: counts shown, percentage hidden under sample floor", async () => {
    const w = mount(ConfirmCentre);
    await flushPromises();
    expect(w.text()).toContain("confirmCentre.rateCounts");
    expect(w.text()).not.toContain("75%");
  });

  it("no wallet element rendered", async () => {
    const w = mount(ConfirmCentre);
    await flushPromises();
    expect(w.text().toLowerCase()).not.toContain("wallet");
    expect(w.text().toLowerCase()).not.toContain("portefeuille");
  });

  it("snooze menu posts no_answer 1h with idempotency key", async () => {
    const w = mount(ConfirmCentre);
    await flushPromises();
    const menuBtn = w.findAll("button")
      .find((b) => b.text().includes("confirmCentre.noAnswer"));
    await menuBtn.trigger("click");
    const snoozeBtn = w.findAll("button")
      .find((b) => b.text() === "confirmCentre.snooze_1h");
    await snoozeBtn.trigger("click");
    await flushPromises();
    expect(apiPost).toHaveBeenCalledWith(
      "/owner/orders/7/confirmation-attempts/",
      expect.objectContaining({ outcome: "no_answer", snooze: "1h" }));
    expect(apiPost.mock.calls[0][1].idempotency_key).toBeTruthy();
  });

  it("unpriced quote: confirm disabled, price door posts quote-price", async () => {
    const w = mount(ConfirmCentre);
    await flushPromises();
    const btn = w.findAll("button")
      .find((b) => b.text() === "confirmCentre.confirm");
    expect(btn.attributes("disabled")).toBeDefined();
    const input = w.find('[data-testid="quote-price-input"]');
    expect(input.exists()).toBe(true);
    await input.setValue("350.50");
    const priceBtn = w.find('[data-testid="quote-price-submit"]');
    expect(priceBtn.text()).toContain("confirmCentre.quotePriceButton");
    await priceBtn.trigger("click");
    await flushPromises();
    expect(apiPost).toHaveBeenCalledWith(
      "/owner/orders/7/quote-price/",
      expect.objectContaining({ amount: "350.50" }));
    expect(apiPost.mock.calls[0][1].idempotency_key).toBeTruthy();
  });

  it("priced quote: total shown, WhatsApp carries amount, confirm posts", async () => {
    apiGet.mockImplementation((url) => Promise.resolve({
      data: url.includes("metrics")
        ? metrics
        : { header, results: [{ ...quoteOrder, quote_price: "300.00", total: "300.00" }] },
    }));
    const w = mount(ConfirmCentre);
    await flushPromises();
    expect(w.text()).toContain("300.00 MAD");
    const wa = w.findAll("a").find((a) => a.text() === "WhatsApp");
    expect(decodeURIComponent(wa.attributes("href")))
      .toContain("confirmCentre.whatsappQuoteText");
    const btn = w.findAll("button")
      .find((b) => b.text() === "confirmCentre.confirm");
    expect(btn.attributes("disabled")).toBeUndefined();
    await btn.trigger("click");
    await flushPromises();
    expect(apiPatch).toHaveBeenCalledWith(
      "/owner/orders/7/status/",
      expect.objectContaining({ status: "confirmed", confirmation_call: true }));
  });
});
