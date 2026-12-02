/**
 * Unit tests for OwnerOrdersCashierModal — the cashier-mode big-total modal of
 * OwnerOrders.vue, extracted into a standalone presentational component
 * (RISK FE-2). The `cashierOrder` state, the settle API call and the
 * `settlingOrderId` guard stay owned by the parent; this component only renders
 * the big-total screen it's given and asks the parent to close/settle via emits
 * (`close`, `settle`).
 */
import { describe, it, expect, vi } from "vitest";
import { mount } from "@vue/test-utils";

vi.mock("../../composables/useI18n", () => ({
  useI18n: () => ({
    t: (k, p) => (p ? `${k}:${JSON.stringify(p)}` : k),
  }),
}));

import OwnerOrdersCashierModal from "../OwnerOrdersCashierModal.vue";

const formatCurrency = (amount, currency = "USD") => `${currency} ${amount}`;

const order = (overrides = {}) => ({
  id: 42,
  order_number: "1042",
  total: "125.00",
  currency: "MAD",
  table_label: null,
  status: "pending",
  ...overrides,
});

// Stub teleport so the modal renders inline (queryable in the wrapper), same
// pattern used by OwnerOrdersFilterSheet.test.js for teleport-based sheets.
const mountModal = (props = {}) =>
  mount(OwnerOrdersCashierModal, {
    props: {
      order: order(),
      settling: false,
      formatCurrency,
      ...props,
    },
    global: { stubs: { teleport: true } },
  });

describe("OwnerOrdersCashierModal", () => {
  it("renders nothing when order is null", () => {
    const w = mountModal({ order: null });
    expect(w.find('[role="dialog"]').exists()).toBe(false);
  });

  it("renders the dialog with the formatted total and order number when open", () => {
    const w = mountModal();
    expect(w.find('[role="dialog"]').exists()).toBe(true);
    expect(w.text()).toContain("ownerOrders.cashierModalTitle");
    expect(w.text()).toContain("MAD 125.00");
    expect(w.text()).toContain("#1042");
  });

  it("shows the table label only when the order has one", () => {
    const wNoTable = mountModal();
    expect(wNoTable.text()).not.toContain("ownerOrders.fulfillmentTable");

    const wTable = mountModal({ order: order({ table_label: "T3" }) });
    expect(wTable.text()).toContain('ownerOrders.fulfillmentTable:{"table":"T3"}');
  });

  // Wave K N-02: one label everywhere (Wave G POS-UX-50) — the settle
  // button reads 'markPaid' for every order status, so a single test
  // documents the one-label rule for both ready and non-ready orders.
  it("labels the settle button 'markPaid' for ready and non-ready orders (one-label rule)", () => {
    for (const status of ["pending", "ready"]) {
      const w = mountModal({ order: order({ status }) });
      expect(w.text()).toContain("ownerOrders.markPaid");
      expect(w.text()).not.toContain("ownerOrders.settleAndClose");
    }
  });

  it("emits close from the cancel button", async () => {
    const w = mountModal();
    const cancelBtn = w.findAll("button").find((b) => b.text() === "common.cancel");
    await cancelBtn.trigger("click");
    expect(w.emitted("close")).toBeTruthy();
  });

  it("emits close when the backdrop is clicked", async () => {
    const w = mountModal();
    const backdrop = w.findAll("div").find((d) => d.classes().includes("backdrop-blur-sm"));
    expect(backdrop).toBeTruthy();
    await backdrop.trigger("click");
    expect(w.emitted("close")).toBeTruthy();
  });

  it("emits settle with the order and the prefilled cash amount from the settle button", async () => {
    const o = order();
    const w = mountModal({ order: o });
    const settleBtn = w.findAll("button").find((b) => b.text().includes("ownerOrders.markPaid"));
    await settleBtn.trigger("click");
    expect(w.emitted("settle")).toBeTruthy();
    // No outstanding on the order → the cash input prefills with the total.
    expect(w.emitted("settle")[0]).toEqual([{ order: o, cashAmount: "125.00" }]);
  });

  it("disables the settle button and shows a spinner while settling", () => {
    const w = mountModal({ settling: true });
    const settleBtn = w.findAll("button").find((b) => b.attributes("disabled") !== undefined);
    expect(settleBtn).toBeTruthy();
    expect(settleBtn.find(".animate-spin").exists()).toBe(true);
  });

  // R11-01: the big number is the NET outstanding, with total + paid-so-far
  // as sub-lines; the cash input prefills with the outstanding and travels
  // with the settle emit.
  it("shows the net outstanding big with total and paid-so-far sub-lines when partially paid", () => {
    const w = mountModal({ order: order({ total: "100.00", outstanding: "60.00", amount_paid: "40.00" }) });
    expect(w.text()).toContain("MAD 60.00");
    expect(w.text()).toContain("MAD 100.00");
    expect(w.text()).toContain("MAD 40");
    expect(w.text()).toContain("ownerOrders.paidLine");
  });

  it("falls back to the total when the order carries no outstanding", () => {
    const w = mountModal();
    expect(w.text()).toContain("MAD 125.00");
    expect(w.text()).not.toContain("ownerOrders.paidLine");
  });

  it("prefills the cash input with the outstanding", () => {
    const w = mountModal({ order: order({ total: "100.00", outstanding: "60.00", amount_paid: "40.00" }) });
    const input = w.find('input[type="number"]');
    expect(input.exists()).toBe(true);
    expect(input.element.value).toBe("60.00");
  });

  it("emits the typed cash amount on settle", async () => {
    const o = order({ total: "100.00", outstanding: "60.00", amount_paid: "40.00" });
    const w = mountModal({ order: o });
    await w.find('input[type="number"]').setValue("55.00");
    const settleBtn = w.findAll("button").find((b) => b.text().includes("ownerOrders.markPaid"));
    await settleBtn.trigger("click");
    // v-model on a number input coerces the typed value to a number (the
    // prefilled value stays the string from the watcher); the parent and the
    // backend both accept either.
    expect(w.emitted("settle")[0]).toEqual([{ order: o, cashAmount: 55 }]);
  });

  it("emits a null cash amount when the cash input is cleared", async () => {
    const o = order({ total: "100.00", outstanding: "60.00", amount_paid: "40.00" });
    const w = mountModal({ order: o });
    await w.find('input[type="number"]').setValue("");
    const settleBtn = w.findAll("button").find((b) => b.text().includes("ownerOrders.markPaid"));
    await settleBtn.trigger("click");
    expect(w.emitted("settle")[0]).toEqual([{ order: o, cashAmount: null }]);
  });

  it("does not disable the settle button when not settling", () => {
    const w = mountModal({ settling: false });
    const settleBtn = w.findAll("button").find((b) => b.text().includes("ownerOrders.markPaid"));
    expect(settleBtn.attributes("disabled")).toBeUndefined();
    expect(settleBtn.find(".animate-spin").exists()).toBe(false);
  });
});
