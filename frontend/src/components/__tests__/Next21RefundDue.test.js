/**
 * Kepoli next21 Track B: refund-due drawer + finite outstanding.
 * Carried: next20 surfaced refund_due / refund_due_by_method in the
 * staff order payload, but no FE surface rendered it -- cash/card
 * cancel refunds owed back to the customer stayed invisible where
 * staff work. WaiterOrderCard (and OwnerOrders) now show the line.
 * Fresh: the cashier modal trusted payload outstanding raw -- a
 * drifted "NaN"/"Infinity"/negative outstanding rendered as the big
 * number and prefilled the cash input with it. Only finite
 * non-negative money counts; drift falls back to a finite total.
 */
import { describe, it, expect, vi } from "vitest";
import { mount } from "@vue/test-utils";

vi.mock("../../composables/useI18n", () => ({
  useI18n: () => ({
    t: (k, p) => (p ? `${k}:${JSON.stringify(p)}` : k),
  }),
}));

import WaiterOrderCard from "../WaiterOrderCard.vue";
import OwnerOrdersCashierModal from "../OwnerOrdersCashierModal.vue";

const order = (overrides = {}) => ({
  id: 5,
  order_number: "1042",
  status: "cancelled",
  created_at: "2026-01-01T00:00:00Z",
  customer_name: "Sam",
  section_name: "",
  scheduled_for: null,
  fulfillment_type: "table",
  delivery_job: null,
  items: [{ id: 1, dish_name: "Pizza", qty: 1 }],
  customer_note: "",
  owner_note: "",
  estimated_ready_minutes: null,
  total: "50",
  currency: "MAD",
  payment_status: "unpaid",
  amount_paid: "0",
  outstanding: "0",
  ...overrides,
});

const fnprops = () => ({
  statusCardClass: () => "cc", orderHeadline: (o) => `HL:${o.order_number}`,
  timeUrgencyClass: () => "tu", timeAgo: () => "2m", formatScheduledFor: () => "later",
  waiterDjChipClass: () => "dj", waiterDjChipLabel: () => "DJ", statusChipClass: () => "sc",
  statusBorderClass: () => "sb", isItemHeld: () => false, canCompPaidOrder: () => true,
  canVoidPaidOrder: () => true, fmtOrderPrice: (a) => `$${a}`, actionBtnClass: () => "ab",
  actionLabel: () => "Start", lowestHeldCourse: () => null,
  orderElapsedLabel: () => "12m", orderElapsedClass: () => "ec",
});

const mountCard = (props = {}) =>
  mount(WaiterOrderCard, {
    props: {
      order: order(), index: 0, canManage: true,
      waiter: { nextStatus: () => null, updatingOrderIds: new Set() },
      firingCourseOrderId: null, allReadyBusyIds: new Set(),
      compingItemId: null, voidingItemId: null,
      itemReadyStatuses: new Set(["preparing", "ready"]),
      terminalStatuses: new Set(["completed", "cancelled"]),
      appendableTableStatuses: new Set(["preparing", "confirmed"]),
      showElapsed: false, showCombos: false,
      ...fnprops(), ...props,
    },
    global: { stubs: { WaiterOrderItem: true } },
  });

describe("next21 refund-due drawer", () => {
  it("shows refund due with per-method split when present", () => {
    const w = mountCard({
      order: order({
        refund_due: "30.00",
        refund_due_by_method: { cash: "20.00", card: "10.00" },
      }),
    });
    expect(w.text()).toContain("ownerOrders.refundDue");
    expect(w.text()).toContain("$30.00");
    expect(w.text()).toContain("cash $20.00");
    expect(w.text()).toContain("card $10.00");
  });

  it("hides refund due when zero, absent or drifted", () => {
    for (const refund_due of ["0.00", undefined, "NaN", "-5"]) {
      const w = mountCard({ order: order({ refund_due }) });
      expect(w.text()).not.toContain("ownerOrders.refundDue");
    }
  });
});

describe("next21 cashier finite outstanding", () => {
  const formatCurrency = (amount, currency = "USD") => `${currency} ${amount}`;
  const mountModal = (o) =>
    mount(OwnerOrdersCashierModal, {
      props: { order: o, settling: false, formatCurrency },
      global: { stubs: { teleport: true } },
    });
  const base = {
    id: 42, order_number: "1042", total: "125.00", currency: "MAD",
    table_label: null, status: "pending",
  };

  it("drifted outstanding falls back to the finite total", () => {
    for (const outstanding of ["NaN", "Infinity", "-5", "abc"]) {
      const w = mountModal({ ...base, outstanding });
      expect(w.text()).toContain("MAD 125.00");
      expect(w.text()).not.toContain("NaN");
      expect(w.text()).not.toContain("Infinity");
      const input = w.find("input");
      if (input.exists()) {
        expect(input.element.value).not.toContain("NaN");
        expect(input.element.value).not.toContain("Infinity");
      }
    }
  });

  it("healthy outstanding still wins over total", () => {
    const w = mountModal({ ...base, outstanding: "40.00" });
    expect(w.text()).toContain("MAD 40.00");
  });
});
