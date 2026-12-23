/**
 * Kepoli next27 Track A (billing): heal-amount door.
 * Fresh: an amount_invalid row (0/negative/NaN drift) only offered
 * Record/Reissue, which the backend always refuses until the
 * amount is healed -- and no heal-amount door existed. It now
 * offers Heal amount; Record/Reissue appear once collectable.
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

describe("AdminBilling next27 heal amount", () => {
  it("due amount-invalid row offers heal amount, not record", async () => {
    _rows = [invoice({ id: 7, status: "due", period_invalid: false,
      period_end: "2027-01-01", amount: "0.00", amount_invalid: true })];
    promptMock
      .mockResolvedValueOnce("99.00")
      .mockResolvedValueOnce("legacy import wrote amount=0");
    wrapper = shallowMount(AdminBilling);
    await flushPromises();
    expect(buttonsWith("adminBilling.recordPayment")).toHaveLength(0);
    expect(wrapper.text()).toContain("adminBilling.amountInvalid");
    const heal = buttonsWith("adminBilling.healAmount");
    expect(heal).toHaveLength(1);
    await heal[0].trigger("click");
    await flushPromises();
    expect(api.post).toHaveBeenCalledWith(
      "/admin/billing/invoices/7/heal-amount/",
      { amount: "99.00", reason: "legacy import wrote amount=0" }
    );
    expect(promptMock).toHaveBeenCalledTimes(2);
    expect(window.prompt).not.toHaveBeenCalled();
    expect(wrapper.text()).toContain("adminBilling.amountHealed");
  });

  it("void amount-invalid row offers heal amount, not reissue", async () => {
    _rows = [invoice({ id: 8, status: "void", period_invalid: false,
      period_end: "2027-01-01", amount: "0.00", amount_invalid: true })];
    promptMock.mockResolvedValue(null);
    wrapper = shallowMount(AdminBilling);
    await flushPromises();
    expect(buttonsWith("adminBilling.reissueInvoice")).toHaveLength(0);
    const heal = buttonsWith("adminBilling.healAmount");
    expect(heal).toHaveLength(1);
    await heal[0].trigger("click");
    await flushPromises();
    expect(api.post).not.toHaveBeenCalled();
  });

  it("collectable row keeps record/reissue and no heal amount", async () => {
    _rows = [
      invoice({ id: 9, status: "due", period_invalid: false,
        period_end: "2027-01-01", amount_invalid: false }),
      invoice({ id: 10, status: "void", period_invalid: false,
        period_end: "2027-01-01", amount_invalid: false }),
    ];
    wrapper = shallowMount(AdminBilling);
    await flushPromises();
    expect(buttonsWith("adminBilling.recordPayment")).toHaveLength(1);
    expect(buttonsWith("adminBilling.reissueInvoice")).toHaveLength(1);
    expect(buttonsWith("adminBilling.healAmount")).toHaveLength(0);
  });
});
