/**
 * Kepoli next24 Track B carried: handed-back double-tap guard.
 * Next22/23 landed the owner+waiter handed-back buttons with no
 * in-flight guard: a double-tap fired two POSTs and two toasts for
 * one hand-back. The waiter card now disables the button after the
 * first click until the refund due clears/changes.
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


describe("next24 waiter refund handed-back double-tap", () => {
  it("second click does not re-emit while hand-back in flight", async () => {
    const w = mountCard({
      order: order({
        refund_due: "30.00",
        refund_due_by_method: { cash: "30.00" },
      }),
    });
    const btn = w.find('[data-testid="refund-handed-back"]');
    expect(btn.exists()).toBe(true);
    await btn.trigger("click");
    await btn.trigger("click");
    expect(w.emitted("refundHandedBack")).toHaveLength(1);
    expect(btn.attributes("disabled")).toBeDefined();
  });
});
