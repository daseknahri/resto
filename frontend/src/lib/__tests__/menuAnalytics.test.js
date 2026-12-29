import { describe, it, expect } from "vitest";
import { deriveMenuAnalytics } from "../menuAnalytics";

describe("deriveMenuAnalytics — menu-only renewal proof", () => {
  it("derives scans, orders started, rate and join funnel from counts", () => {
    const kpis = deriveMenuAnalytics({
      days: 30,
      counts: {
        menu_view: 200,
        dish_view: 80,
        category_view: 40,
        order_handoff_click: 25,
        join_prompt_view: 20,
        join_prompt_click: 6,
        join_prompt_dismiss: 10,
        join_complete: 4,
      },
      top_dishes: [{ dish_slug: "couscous", count: 12 }],
      top_categories: [],
    });
    expect(kpis.menuViews).toBe(200);
    expect(kpis.ordersStarted).toBe(25);
    expect(kpis.whatsappHandoffs).toBe(25);
    expect(kpis.handoffRatePct).toBe(12.5);
    expect(kpis.joinPromptViews).toBe(20);
    expect(kpis.joinCompletes).toBe(4);
    expect(kpis.topDishes).toHaveLength(1);
    expect(kpis.hasActivity).toBe(true);
  });

  it("empty/missing summary is zeros, never NaN", () => {
    for (const input of [null, undefined, {}, { counts: {} }]) {
      const kpis = deriveMenuAnalytics(input);
      expect(kpis.menuViews).toBe(0);
      expect(kpis.ordersStarted).toBe(0);
      expect(kpis.handoffRatePct).toBe(0);
      expect(kpis.hasActivity).toBe(false);
      expect(kpis.topDishes).toEqual([]);
    }
  });

  it("impossible handoff rate renders null, never over 100%", () => {
    const kpis = deriveMenuAnalytics({
      counts: { menu_view: 10, order_handoff_click: 25 },
    });
    expect(kpis.handoffRatePct).toBeNull();
    const noViews = deriveMenuAnalytics({
      counts: { menu_view: 0, order_handoff_click: 3 },
    });
    expect(noViews.handoffRatePct).toBeNull();
  });

  it("dish-only activity is activity; top dish slug reads as words", () => {
    const kpis = deriveMenuAnalytics({
      counts: { dish_view: 5 },
      top_dishes: [{ dish_slug: "couscous-royal", count: 3 }],
    });
    expect(kpis.hasActivity).toBe(true);
    expect(kpis.topDishes[0].label).toBe("couscous royal");
  });

  it("ordersStartedEver passes through; missing/garbage is null, not zero", () => {
    expect(
      deriveMenuAnalytics({ counts: {}, orders_started_ever: 4 }).ordersStartedEver
    ).toBe(4);
    expect(deriveMenuAnalytics({ counts: {} }).ordersStartedEver).toBeNull();
    expect(
      deriveMenuAnalytics({ counts: {}, orders_started_ever: "x" }).ordersStartedEver
    ).toBeNull();
    expect(
      deriveMenuAnalytics({ counts: {}, orders_started_ever: 0 }).ordersStartedEver
    ).toBe(0);
  });

  it("ignores negative/garbage counts (privacy-safe aggregates only)", () => {
    const kpis = deriveMenuAnalytics({
      counts: { menu_view: -5, order_handoff_click: "x", dish_view: null },
    });
    expect(kpis.menuViews).toBe(0);
    expect(kpis.ordersStarted).toBe(0);
    expect(kpis.dishViews).toBe(0);
  });
});
