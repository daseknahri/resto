/**
 * Kepoli next22 Track B fresh: refund-due finite-only.
 * Next21 rendered refund_due with a Number(x) > 0 guard, which
 * Infinity passes -- a drifted "Infinity" refund_due (or split
 * entry) rendered as money owed. Only finite positive counts.
 */
import { describe, it, expect, vi } from "vitest";
import { mount } from "@vue/test-utils";

vi.mock("../../composables/useI18n", () => ({
  useI18n: () => ({
    t: (k, p) => (p ? `${k}:${JSON.stringify(p)}` : k),
  }),
}));

import WaiterOrderCard from "../WaiterOrderCard.vue";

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


describe("next22 refund-due finite-only", () => {
  it("hides Infinity refund due", () => {
    for (const refund_due of ["Infinity", "-Infinity"]) {
      const w = mountCard({ order: order({ refund_due }) });
      expect(w.text()).not.toContain("ownerOrders.refundDue");
      expect(w.text()).not.toContain("Infinity");
    }
  });

  it("drops Infinity split entries, keeps finite ones", () => {
    const w = mountCard({
      order: order({
        refund_due: "20.00",
        refund_due_by_method: { cash: "20.00", card: "Infinity" },
      }),
    });
    expect(w.text()).toContain("cash $20.00");
    expect(w.text()).not.toContain("Infinity");
  });

  it("healthy refund due still shows", () => {
    const w = mountCard({
      order: order({
        refund_due: "30.00",
        refund_due_by_method: { cash: "30.00" },
      }),
    });
    expect(w.text()).toContain("$30.00");
  });
});
