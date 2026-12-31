/**
 * Billable-order revenue derivation (P0 truth, 31 Dec 2026).
 *
 * Single FE mirror of the backend dashboard derivation:
 * backend/menu/commission.py COMMISSIONABLE_STATUSES, used by
 * sales.views revenue_summary.daily. pending/scheduled can still be
 * cancelled before the kitchen commits; cancelled was refunded.
 * Any client-side fallback that reports count/revenue must use this
 * list so it can never disagree with the dashboard aggregate.
 */
export const BILLABLE_ORDER_STATUSES = Object.freeze([
  "confirmed",
  "preparing",
  "ready",
  "out_for_delivery",
  "completed",
]);

const BILLABLE = new Set(BILLABLE_ORDER_STATUSES);

export function isBillableOrder(order) {
  return BILLABLE.has(order?.status);
}

/** { count, revenue } over billable orders only; malformed totals read 0. */
export function billableOrderTotals(orders) {
  let count = 0;
  let revenue = 0;
  for (const order of Array.isArray(orders) ? orders : []) {
    if (!isBillableOrder(order)) continue;
    count += 1;
    revenue += Number(order.total) || 0;
  }
  return { count, revenue };
}
