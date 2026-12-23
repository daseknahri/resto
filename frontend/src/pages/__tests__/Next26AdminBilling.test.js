/**
 * Kepoli next26 Track A (billing): AdminBilling dead-end doors.
 * Fresh: a void + period_invalid row only offered Reissue, which
 * the backend always refuses until the period is healed -- and the
 * heal button only existed on non-void rows, so that row was a
 * dead end on this page. Carried: paid rows had no Reverse door
 * (reverse-payment API since next18; heal/void/reissue doors were
 * added in next25, reverse was the last missing one), so a payment
 * recorded on the wrong invoice could not be undone here.
 * Wallet OFF.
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
vi.mock("../../lib/api", () => ({
  default: {
    get: vi.fn(() =>
      Promise.resolve({
        data: { invoices: _rows, total: _rows.length, has_more: false },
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

import AdminBilling from "../AdminBilling.vue";
import api from "../../lib/api";

const invoice = (overrides = {}) => ({
  id: 1,
  tenant_name: "Chez Test",
  tenant_slug: "chez-test",
  period_start: "2026-12-01",
  period_end: "2026-11-01",
  due_date: "2026-12-01",
  plan_code: "basic",
  amount: "99.00",
  currency: "MAD",
  status: "void",
  period_invalid: true,
  is_overdue: false,
  recorded_by: null,
  paid_at: null,
  payment_method: "cash",
  ...overrides,
});

let wrapper;
beforeEach(() => {
  _rows = [];
  api.get.mockClear();
  api.get.mockImplementation(() =>
    Promise.resolve({
      data: { invoices: _rows, total: _rows.length, has_more: false },
    })
  );
  api.post.mockClear();
  api.post.mockResolvedValue({ data: {} });
  window.confirm = vi.fn(() => true);
  window.prompt = vi.fn(() => "native");
  confirmMock.mockClear();
  confirmMock.mockResolvedValue(true);
  promptMock.mockClear();
  promptMock.mockResolvedValue("reason text");
});
afterEach(() => {
  wrapper?.unmount();
});

const buttonsWith = (key) =>
  wrapper.findAll("button").filter((b) => b.text().includes(key));

describe("AdminBilling next26 void-invalid heal + paid reverse", () => {
  it("void invalid row offers heal, not the always-refused reissue", async () => {
    _rows = [invoice({ id: 7 })];
    // Integrator union (uiux23-d): heal asks period end then reason
    // through the app PromptModal; window.prompt is never used.
    promptMock
      .mockResolvedValueOnce("2027-01-01")
      .mockResolvedValueOnce("legacy import fixed the period");
    wrapper = shallowMount(AdminBilling);
    await flushPromises();
    expect(buttonsWith("adminBilling.reissueInvoice")).toHaveLength(0);
    const heal = buttonsWith("adminBilling.healPeriod");
    expect(heal).toHaveLength(1);
    await heal[0].trigger("click");
    await flushPromises();
    expect(api.post).toHaveBeenCalledWith(
      "/admin/billing/invoices/7/heal-period/",
      { period_end: "2027-01-01", reason: "legacy import fixed the period" }
    );
    expect(promptMock).toHaveBeenCalledTimes(2);
    expect(window.prompt).not.toHaveBeenCalled();
    expect(wrapper.text()).toContain("adminBilling.healed");
  });

  it("paid row offers reverse-payment with an audited reason", async () => {
    _rows = [
      invoice({
        id: 3,
        status: "paid",
        period_invalid: false,
        period_end: "2027-01-01",
        recorded_by: "admin",
        paid_at: "2026-12-02T10:00:00Z",
      }),
      invoice({
        id: 4,
        status: "due",
        period_invalid: false,
        period_end: "2027-01-01",
      }),
    ];
    promptMock.mockResolvedValue("recorded on the wrong invoice");
    wrapper = shallowMount(AdminBilling);
    await flushPromises();
    const reverse = buttonsWith("adminBilling.reversePayment");
    expect(reverse).toHaveLength(1);
    await reverse[0].trigger("click");
    await flushPromises();
    expect(api.post).toHaveBeenCalledWith(
      "/admin/billing/invoices/3/reverse-payment/",
      { reason: "recorded on the wrong invoice" }
    );
    expect(window.prompt).not.toHaveBeenCalled();
    expect(wrapper.text()).toContain("adminBilling.reversed");
  });

  it("does not reverse when the reason prompt is cancelled", async () => {
    _rows = [
      invoice({
        id: 3,
        status: "paid",
        period_invalid: false,
        period_end: "2027-01-01",
      }),
    ];
    promptMock.mockResolvedValue(null);
    wrapper = shallowMount(AdminBilling);
    await flushPromises();
    await buttonsWith("adminBilling.reversePayment")[0].trigger("click");
    await flushPromises();
    expect(api.post).not.toHaveBeenCalled();
  });
});
