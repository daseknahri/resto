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

const confirmMock = vi.fn(() => Promise.resolve(true));
const promptMock = vi.fn(() => Promise.resolve("issued by mistake"));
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
  api.get.mockClear();
  api.get.mockImplementation(() =>
    Promise.resolve({
      data: { invoices: _rows, total: _rows.length, has_more: false },
    })
  );
  api.post.mockClear();
  api.post.mockResolvedValue({ data: {} });
  confirmMock.mockClear(); confirmMock.mockResolvedValue(true);
  promptMock.mockClear(); promptMock.mockResolvedValue("issued by mistake");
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

  it("confirms before recording a payment and honours cancel", async () => {
    _rows = [invoice({ id: 1, status: "due" })];
    confirmMock.mockResolvedValue(false);
    wrapper = shallowMount(AdminBilling);
    await flushPromises();
    const button = wrapper
      .findAll("button")
      .find((b) => b.text().includes("adminBilling.recordPayment"));
    await button.trigger("click");
    await flushPromises();
    expect(confirmMock).toHaveBeenCalled();
    expect(api.post).not.toHaveBeenCalled();

    confirmMock.mockResolvedValue(true);
    await button.trigger("click");
    await flushPromises();
    expect(api.post).toHaveBeenCalledWith(
      "/admin/billing/invoices/1/record-cash/",
      expect.objectContaining({ amount: "99.00", method: "cash" })
    );
  });

  it("voids an unpaid invoice with a prompted reason", async () => {
    _rows = [invoice({ id: 1, status: "due" }), invoice({ id: 2, status: "paid" })];
    wrapper = shallowMount(AdminBilling);
    await flushPromises();
    const buttons = wrapper
      .findAll("button")
      .filter((b) => b.text().includes("adminBilling.voidInvoice"));
    expect(buttons).toHaveLength(1);
    await buttons[0].trigger("click");
    await flushPromises();
    expect(promptMock).toHaveBeenCalled();
    expect(api.post).toHaveBeenCalledWith("/admin/billing/invoices/1/void/", {
      reason: "issued by mistake",
    });
  });

  it("searches by tenant and loads more pages (next6 A)", async () => {
    api.get
      .mockResolvedValueOnce({
        data: { invoices: [invoice({ id: 1 })], total: 2, has_more: true, next_cursor: "cur1" },
      })
      .mockResolvedValueOnce({
        data: { invoices: [invoice({ id: 2 })], total: 2, has_more: false },
      })
      .mockResolvedValueOnce({
        data: { invoices: [invoice({ id: 1 })], total: 1, has_more: false },
      });
    wrapper = shallowMount(AdminBilling);
    await flushPromises();
    const loadMore = wrapper
      .findAll("button")
      .find((b) => b.text().includes("adminBilling.loadMore"));
    expect(loadMore).toBeTruthy();
    await loadMore.trigger("click");
    await flushPromises();
    expect(api.get).toHaveBeenLastCalledWith("/admin/billing/invoices/", {
      params: { limit: 500, cursor: "cur1" },
    });
    expect(wrapper.findAll("article")).toHaveLength(2);

    await wrapper.find('input[type="search"]').setValue("chez");
    await wrapper.find("form").trigger("submit");
    await flushPromises();
    expect(api.get).toHaveBeenLastCalledWith("/admin/billing/invoices/", {
      params: { limit: 500, offset: 0, q: "chez" },
    });
    expect(wrapper.findAll("article")).toHaveLength(1);
  });

  it("surfaces the backend refusal detail", async () => {
    _rows = [invoice({ id: 1, status: "due" })];
    api.post.mockRejectedValueOnce({
      response: { data: { detail: "already recorded as paid by cash" } },
    });
    wrapper = shallowMount(AdminBilling);
    await flushPromises();
    const button = wrapper
      .findAll("button")
      .find((b) => b.text().includes("adminBilling.recordPayment"));
    await button.trigger("click");
    await flushPromises();
    expect(wrapper.text()).toContain("already recorded as paid by cash");
  });
});
