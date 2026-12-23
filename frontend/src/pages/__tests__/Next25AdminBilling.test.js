/**
 * Kepoli next25 Track A (billing): admin heal-period FE button.
 * Carried: next24 added the heal-period API + period_invalid flag,
 * but AdminBilling never showed the flag, offered record-payment on
 * an unpayable invalid row, and had no heal door -- void (write-off)
 * was the only button. Fresh: void rows likewise had no reissue
 * door in admin (API since next19), so an admin void was final
 * from this page. Wallet OFF.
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
  status: "suspended",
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
  confirmMock.mockClear(); confirmMock.mockResolvedValue(true);
  promptMock.mockClear(); promptMock.mockResolvedValue("reason text");
});
afterEach(() => {
  wrapper?.unmount();
});

const buttonsWith = (key) =>
  wrapper.findAll("button").filter((b) => b.text().includes(key));

describe("AdminBilling next25 heal/reissue", () => {
  it("flags period_invalid, hides record-payment, heals via prompts", async () => {
    _rows = [invoice({ id: 7 })];
    // Integrator union (uiux23-d): app PromptModal, not window.prompt.
    promptMock
      .mockResolvedValueOnce("2027-01-01")
      .mockResolvedValueOnce("legacy import fixed the period");
    wrapper = shallowMount(AdminBilling);
    await flushPromises();
    expect(wrapper.text()).toContain("adminBilling.periodInvalid");
    expect(buttonsWith("adminBilling.recordPayment")).toHaveLength(0);
    const heal = buttonsWith("adminBilling.healPeriod");
    expect(heal).toHaveLength(1);
    await heal[0].trigger("click");
    await flushPromises();
    expect(promptMock).toHaveBeenCalledTimes(2);
    expect(window.prompt).not.toHaveBeenCalled();
    expect(api.post).toHaveBeenCalledWith(
      "/admin/billing/invoices/7/heal-period/",
      { period_end: "2027-01-01", reason: "legacy import fixed the period" }
    );
    expect(wrapper.text()).toContain("adminBilling.healed");
  });

  it("does not heal when the period end is not a date", async () => {
    _rows = [invoice({ id: 7 })];
    promptMock.mockResolvedValue("next month");
    wrapper = shallowMount(AdminBilling);
    await flushPromises();
    await buttonsWith("adminBilling.healPeriod")[0].trigger("click");
    await flushPromises();
    expect(api.post).not.toHaveBeenCalled();
  });

  it("offers reissue only on void rows and posts the reason", async () => {
    _rows = [
      invoice({ id: 1, status: "void", period_invalid: false }),
      invoice({
        id: 2,
        status: "due",
        period_invalid: false,
        period_end: "2027-01-01",
      }),
    ];
    promptMock.mockResolvedValue("voided by mistake");
    wrapper = shallowMount(AdminBilling);
    await flushPromises();
    expect(buttonsWith("adminBilling.healPeriod")).toHaveLength(0);
    const reissue = buttonsWith("adminBilling.reissueInvoice");
    expect(reissue).toHaveLength(1);
    await reissue[0].trigger("click");
    await flushPromises();
    expect(api.post).toHaveBeenCalledWith(
      "/admin/billing/invoices/1/reissue/",
      { reason: "voided by mistake" }
    );
    expect(wrapper.text()).toContain("adminBilling.reissued");
  });
});
