/**
 * Kepoli next23 Track B carried: waiter mark-refunded button.
 * Next22 landed the handed-back action + OwnerOrders button, but the
 * waiter card only showed the refund-due line -- the person holding
 * the cash could not clear it. The card now emits refundHandedBack.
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


describe("next23 waiter refund handed-back", () => {
  it("button shows with a finite refund due and emits on click", async () => {
    const w = mountCard({
      order: order({
        refund_due: "30.00",
        refund_due_by_method: { cash: "30.00" },
      }),
    });
    const btn = w.find('[data-testid="refund-handed-back"]');
    expect(btn.exists()).toBe(true);
    expect(btn.text()).toContain("ownerOrders.refundHandedBack");
    await btn.trigger("click");
    expect(w.emitted("refundHandedBack")).toHaveLength(1);
  });

  it("no button when nothing is due or the due is drifted", () => {
    for (const refund_due of ["0.00", "Infinity", undefined]) {
      const w = mountCard({ order: order({ refund_due }) });
      expect(w.find('[data-testid="refund-handed-back"]').exists())
        .toBe(false);
    }
  });
});
