/**
 * Menu-only renewal proof: derive owner-visible KPIs from the aggregate
 * analytics summary (GET /api/analytics/summary/).
 *
 * Privacy-safe by construction: the summary carries event counts and top
 * dish/category slugs only — no session ids, phone numbers or customer
 * data ever reach this layer. Tenant scoping is server-side (the events
 * live in the tenant schema).
 *
 * Definitions (honest labels for a WhatsApp product):
 * - menuViews: menu_view events — a QR scan lands on the menu, so this is
 *   the scan/view count the owner renews on.
 * - whatsappHandoffs / ordersStarted: order_handoff_click — the customer
 *   tapped through to WhatsApp with a cart. It is an order STARTED, not a
 *   confirmed sale (confirmation happens in the WhatsApp chat), and the UI
 *   must say so.
 * - join funnel: post-handoff platform-join prompt views/clicks/completes.
 */
export function deriveMenuAnalytics(summary) {
  const counts = summary?.counts || {};
  const num = (key) => {
    const v = Number(counts[key] || 0);
    return Number.isFinite(v) && v > 0 ? v : 0;
  };
  const menuViews = num("menu_view");
  const whatsappHandoffs = num("order_handoff_click");
  // All-time handoffs (checklist first-order tick): null when the
  // backend did not send it, so callers can fall back to the window
  // count instead of reading a false zero.
  const everRaw = Number(summary?.orders_started_ever);
  const ordersStartedEver =
    summary?.orders_started_ever == null || !Number.isFinite(everRaw) || everRaw < 0
      ? null
      : everRaw;
  return {
    days: Number(summary?.days || 30),
    menuViews,
    dishViews: num("dish_view"),
    categoryViews: num("category_view"),
    whatsappHandoffs,
    ordersStarted: whatsappHandoffs,
    ordersStartedEver,
    // Repeat handoff taps can outnumber counted views; a >100% "share of
    // views" is impossible, so render null (UI shows an em dash) instead
    // of a fabricated rate. 0 views + 0 handoffs stays an honest 0.
    handoffRatePct:
      whatsappHandoffs > menuViews
        ? null
        : menuViews > 0
          ? Math.round((whatsappHandoffs / menuViews) * 1000) / 10
          : 0,
    joinPromptViews: num("join_prompt_view"),
    joinPromptClicks: num("join_prompt_click"),
    joinPromptDismissals: num("join_prompt_dismiss"),
    joinCompletes: num("join_complete"),
    // Slugs are URL text (couscous-royal); owners read words, not slugs.
    topDishes: (Array.isArray(summary?.top_dishes) ? summary.top_dishes : []).map(
      (d) => ({ ...d, label: String(d?.dish_slug || "").replace(/[-_]+/g, " ") })
    ),
    topCategories: Array.isArray(summary?.top_categories) ? summary.top_categories : [],
    hasActivity:
      menuViews > 0 ||
      whatsappHandoffs > 0 ||
      num("dish_view") > 0 ||
      num("category_view") > 0 ||
      num("join_prompt_view") > 0 ||
      (Array.isArray(summary?.top_dishes) && summary.top_dishes.length > 0),
  };
}

export default deriveMenuAnalytics;
