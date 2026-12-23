/**
 * Kepoli next28 Track A (billing): due-date-only heal door.
 * Carried: a valid-period row with a drifted due_date (outside the
 * period) had no flag and no heal door -- heal-period refused
 * "already valid", so it stayed not-due for a year or overdue
 * before its period. It now flags dueDateInvalid and offers Heal
 * period (prompt defaults to the current period end, period kept).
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
  period_end: "2027-01-01",
  due_date: "2027-12-01",
  plan_code: "basic",
  amount: "99.00",
  currency: "MAD",
  status: "due",
  period_invalid: false,
  amount_invalid: false,
  due_date_invalid: true,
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

describe("AdminBilling next28 due-date heal", () => {
  it("due-date-invalid row flags and heals keeping period end", async () => {
    _rows = [invoice({ id: 7 })];
    promptMock
      .mockResolvedValueOnce("2027-01-01")
      .mockResolvedValueOnce("due date drifted a year");
    wrapper = shallowMount(AdminBilling);
    await flushPromises();
    expect(wrapper.text()).toContain("adminBilling.dueDateInvalid");
    const heal = buttonsWith("adminBilling.healPeriod");
    expect(heal).toHaveLength(1);
    await heal[0].trigger("click");
    await flushPromises();
    expect(api.post).toHaveBeenCalledWith(
      "/admin/billing/invoices/7/heal-period/",
      { period_end: "2027-01-01", reason: "due date drifted a year" }
    );
    // Integrator union: app modal, due-only default = period end.
    expect(promptMock.mock.calls[0][0].initialValue).toBe("2027-01-01");
    expect(window.prompt).not.toHaveBeenCalled();
  });

  it("void due-date-invalid row offers heal period", async () => {
    _rows = [invoice({ id: 8, status: "void" })];
    promptMock.mockResolvedValue(null);
    wrapper = shallowMount(AdminBilling);
    await flushPromises();
    expect(buttonsWith("adminBilling.healPeriod")).toHaveLength(1);
  });

  it("normal row has no due flag or heal period", async () => {
    _rows = [invoice({ id: 9, due_date: "2026-12-01",
      due_date_invalid: false })];
    wrapper = shallowMount(AdminBilling);
    await flushPromises();
    expect(wrapper.text()).not.toContain("adminBilling.dueDateInvalid");
    expect(buttonsWith("adminBilling.healPeriod")).toHaveLength(0);
    expect(buttonsWith("adminBilling.recordPayment")).toHaveLength(1);
  });
});
