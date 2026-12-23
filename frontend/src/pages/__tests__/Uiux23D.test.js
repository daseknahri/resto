/**
 * Uiux23 Track D proof tests (23 Dec 2026): admin + cross-cutting.
 * 1. Heal API-only gap (next24): period_invalid invoice must surface a
 *    warning + heal button, must NOT offer record-payment (unpayable),
 *    heal posts reason to heal-period endpoint.
 * 2. AdminBilling was the only page on native window.confirm/prompt;
 *    it must use the app confirm/prompt modals, i18n status/filter
 *    labels, aria-pressed filters, retry on load error.
 * 3. AdminRatingModeration: stars need an accessible label + clamped
 *    score (repeat(5-score) throws for score>5), hide needs confirm,
 *    load error needs retry.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { shallowMount, flushPromises } from "@vue/test-utils";

vi.mock("../../composables/useI18n", () => ({
  useI18n: () => ({
    t: (k, p) => (p ? `${k}(${JSON.stringify(p)})` : k),
    currentLocale: { value: "en" },
  }),
}));

let _rows = [];
let _reports = [];
vi.mock("../../lib/api", () => ({
  default: {
    get: vi.fn((url) =>
      Promise.resolve({
        data: url.includes("rating")
          ? { results: _reports }
          : { invoices: _rows, total: _rows.length, has_more: false },
      })
    ),
    post: vi.fn(() => Promise.resolve({ data: {} })),
  },
}));

const confirmMock = vi.fn(() => Promise.resolve(true));
const promptMock = vi.fn(() => Promise.resolve("reason text"));
vi.mock("../../composables/useConfirmModal", () => ({
  useConfirmModal: () => ({ confirm: confirmMock }),
}));
vi.mock("../../composables/usePromptModal", () => ({
  usePromptModal: () => ({ prompt: promptMock }),
}));
vi.mock("../../stores/toast", () => ({
  useToastStore: () => ({ show: vi.fn() }),
}));

import AdminBilling from "../AdminBilling.vue";
import AdminRatingModeration from "../AdminRatingModeration.vue";
import api from "../../lib/api";

const invoice = (o = {}) => ({
  id: 1, tenant_name: "Chez Test", tenant_slug: "chez-test",
  period_start: "2027-01-01", period_end: "2026-12-01",
  due_date: "2026-12-01", plan_code: "basic", amount: "99.00",
  currency: "MAD", status: "suspended", recorded_by: null,
  paid_at: null, payment_method: "cash", ...o,
});

let wrapper;
beforeEach(() => {
  _rows = []; _reports = [];
  api.get.mockClear(); api.post.mockClear();
  api.post.mockResolvedValue({ data: {} });
  confirmMock.mockClear(); confirmMock.mockResolvedValue(true);
  promptMock.mockClear(); promptMock.mockResolvedValue("reason text");
  window.confirm = vi.fn(() => true);
  window.prompt = vi.fn(() => "native");
});
afterEach(() => wrapper?.unmount());

describe("Uiux23D AdminBilling heal + dialogs", () => {
  it("period_invalid: warning + heal button, no record-payment, heal posts reason", async () => {
    _rows = [invoice({ period_invalid: true })];
    wrapper = shallowMount(AdminBilling);
    await flushPromises();
    expect(wrapper.text()).toContain("adminBilling.periodInvalid");
    const texts = wrapper.findAll("button").map((b) => b.text());
    expect(texts.some((x) => x.includes("adminBilling.recordPayment"))).toBe(false);
    const heal = wrapper.findAll("button").find((b) => b.text().includes("adminBilling.healPeriod"));
    expect(heal).toBeTruthy();
    // Integrator union (next25 A): heal asks corrected period end
    // first, then reason; payload carries both.
    promptMock.mockReset();
    promptMock
      .mockResolvedValueOnce("2027-01-31")
      .mockResolvedValueOnce("reason text");
    await heal.trigger("click");
    await flushPromises();
    expect(promptMock).toHaveBeenCalledTimes(2);
    expect(window.prompt).not.toHaveBeenCalled();
    expect(api.post).toHaveBeenCalledWith(
      "/admin/billing/invoices/1/heal-period/",
      { period_end: "2027-01-31", reason: "reason text" });
  });

  it("record/void use app modals, never native dialogs; status+filter labels i18n", async () => {
    _rows = [invoice({ status: "due", period_invalid: false })];
    wrapper = shallowMount(AdminBilling);
    await flushPromises();
    expect(wrapper.text()).toContain("adminBilling.statusDue");
    const filterBtns = wrapper.findAll("button").filter((b) => b.attributes("aria-pressed") !== undefined);
    expect(filterBtns.length).toBeGreaterThanOrEqual(7);
    expect(wrapper.text()).toContain("adminBilling.statusOverdue");
    const rec = wrapper.findAll("button").find((b) => b.text().includes("adminBilling.recordPayment"));
    await rec.trigger("click"); await flushPromises();
    expect(confirmMock).toHaveBeenCalled();
    expect(window.confirm).not.toHaveBeenCalled();
    const vd = wrapper.findAll("button").find((b) => b.text().includes("adminBilling.voidInvoice"));
    await vd.trigger("click"); await flushPromises();
    expect(promptMock).toHaveBeenCalled();
    expect(window.prompt).not.toHaveBeenCalled();
  });

  it("load error offers retry that reloads", async () => {
    api.get.mockRejectedValueOnce(new Error("down"));
    wrapper = shallowMount(AdminBilling);
    await flushPromises();
    const retry = wrapper.findAll("button").find((b) => b.text().includes("common.retry"));
    expect(retry).toBeTruthy();
    await retry.trigger("click"); await flushPromises();
    expect(api.get.mock.calls.length).toBeGreaterThanOrEqual(2);
  });
});

describe("Uiux23D AdminRatingModeration", () => {
  const report = (o = {}) => ({
    id: 7, tenant_name: "Chez", tenant_slug: "chez", score: 2,
    reason: "spam", order_number: "42", comment: "bad",
    reported_by: "a@b.c", created_at: "2026-12-20T10:00:00Z", ...o,
  });

  it("stars have accessible label and out-of-range score does not crash", async () => {
    _reports = [report({ score: 9 })];
    wrapper = shallowMount(AdminRatingModeration);
    await flushPromises();
    expect(wrapper.html()).toContain("adminRatings.scoreLabel");
  });

  it("hide asks confirm first and honours cancel", async () => {
    _reports = [report()];
    confirmMock.mockResolvedValue(false);
    wrapper = shallowMount(AdminRatingModeration);
    await flushPromises();
    await wrapper.find("[data-testid='admin-rating-hide']").trigger("click");
    await flushPromises();
    expect(confirmMock).toHaveBeenCalled();
    expect(api.post).not.toHaveBeenCalled();
  });

  it("load error offers retry", async () => {
    api.get.mockRejectedValueOnce(new Error("down"));
    wrapper = shallowMount(AdminRatingModeration);
    await flushPromises();
    const retry = wrapper.findAll("button").find((b) => b.text().includes("common.retry"));
    expect(retry).toBeTruthy();
    await retry.trigger("click"); await flushPromises();
    expect(api.get.mock.calls.length).toBeGreaterThanOrEqual(2);
  });
});
