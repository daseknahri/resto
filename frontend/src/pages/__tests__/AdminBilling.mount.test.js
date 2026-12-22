/**
 * Mount test for AdminBilling.vue (platform-admin cash ledger).
 * Regression (21 Dec next3 A): the empty-state referenced an undefined
 * `visible` (the list is `invoices`), so the page threw on render as
 * soon as loading finished; void invoices also offered a record-
 * payment button the backend always refuses.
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

import AdminBilling from "../AdminBilling.vue";

const invoice = (overrides = {}) => ({
  id: 1,
  tenant_name: "Chez Test",
  tenant_slug: "chez-test",
  period_start: "2026-12-01",
  period_end: "2027-01-01",
  due_date: "2026-12-01",
  plan_code: "basic",
  amount: "99.00",
  currency: "MAD",
  status: "due",
  recorded_by: null,
  paid_at: null,
  payment_method: "cash",
  ...overrides,
});

let wrapper;
beforeEach(() => {
  _rows = [];
});
afterEach(() => {
  wrapper?.unmount();
});

describe("AdminBilling", () => {
  it("renders the empty state after loading (no undefined visible)", async () => {
    wrapper = shallowMount(AdminBilling);
    await flushPromises();
    expect(wrapper.text()).toContain("adminBilling.empty");
  });

  it("offers record-payment for due invoices but not void ones", async () => {
    _rows = [invoice({ id: 1, status: "due" }), invoice({ id: 2, status: "void" })];
    wrapper = shallowMount(AdminBilling);
    await flushPromises();
    const buttons = wrapper
      .findAll("button")
      .filter((b) => b.text().includes("adminBilling.recordPayment"));
    expect(buttons).toHaveLength(1);
  });
});
