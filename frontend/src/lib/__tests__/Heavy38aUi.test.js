// Heavy38-A UI (25 Dec 2026) — residuals + fresh hunt on heavy37
// integrate 9f8b44c9:
// 1. AdminDeliveryZones form inputs + draw-map mutations stayed live
//    while saving (heavy37 residual; payload snapshotted, edits lost).
// 2. StepDishes weight knobs (unit_step/min_qty/tolerance) + pack
//    knobs had no client validation in QuickDish OR the editor
//    (heavy37 residual): negative step/min reached persist, server
//    400 / silent clamp; tolerance unbounded client-side.
// 3. OwnerHome negative daily goal silently no-oped on save
//    (heavy37 residual; no field error, no announcement).
// 4. Fresh: delivery-pricing / promotion / happy-hour drawers kept
//    every field (and day/category toggles) editable while the save
//    POST was in flight; success closes directly, edits lost.
// 5. Ride/SendPackage schedule date/time grid-cols-2 inputs lacked
//    min-w-0 (320px squeeze, heavy37 residual).
import { describe, expect, it, vi, beforeEach } from "vitest";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { mount } from "@vue/test-utils";

vi.mock("../../composables/useI18n", () => ({
  useI18n: () => ({ t: (k) => k, formatPrice: (v) => `$${Number(v).toFixed(2)}`, currentLocale: { value: "en" } }),
}));

import OwnerPromotionFormDrawer from "../../components/OwnerPromotionFormDrawer.vue";
import OwnerHappyHourFormDrawer from "../../components/OwnerHappyHourFormDrawer.vue";
import AdminConsoleDeliveryPricingDrawer from "../../components/AdminConsoleDeliveryPricingDrawer.vue";

const root = resolve(__dirname, "../..");
const read = (rel) => readFileSync(resolve(root, rel), "utf8");
const mountOpts = { global: { stubs: { Teleport: true } }, attachTo: document.body };

describe("heavy38a drawers locked while saving (mounted)", () => {
  beforeEach(() => { document.body.innerHTML = ""; });

  it("OwnerPromotionFormDrawer submitting disables fields + day toggles", () => {
    const form = { name: "x", description: "", code: "", promo_type: "percentage", discount_value: 10, min_order_amount: 0, days: [], time_start: "", time_end: "", active_from: "", active_until: "", max_uses: "", is_active: true };
    const w = mount(OwnerPromotionFormDrawer, {
      ...mountOpts,
      props: { open: true, submitting: true, form, promoTypes: [{ value: "percentage", label: "Pct" }], dayOptions: [{ key: "mon", label: "Mon" }] },
    });
    const inputs = w.findAll("input");
    expect(inputs.length).toBeGreaterThanOrEqual(8);
    inputs.forEach((i) => expect(i.element.matches(":disabled")).toBe(true));
    const dayBtn = w.findAll("button").find((b) => b.text() === "Mon");
    expect(dayBtn.element.matches(":disabled")).toBe(true);
    w.unmount();
  });

  it("OwnerHappyHourFormDrawer submitting disables fields + toggles", () => {
    const form = { name: "x", percent_off: 10, start_time: "17:00", end_time: "19:00", days: [], category_ids: [], is_active: true };
    const w = mount(OwnerHappyHourFormDrawer, {
      ...mountOpts,
      props: { open: true, submitting: true, form, dayOptions: [{ value: "mon", label: "Mon" }], categories: [{ id: 1, name: "Cat" }] },
    });
    const inputs = w.findAll("input");
    expect(inputs.length).toBeGreaterThanOrEqual(4);
    inputs.forEach((i) => expect(i.element.matches(":disabled")).toBe(true));
    const catBtn = w.findAll("button").find((b) => b.text() === "Cat");
    expect(catBtn.element.matches(":disabled")).toBe(true);
    w.unmount();
  });

  it("AdminConsoleDeliveryPricingDrawer saving disables fields + close", () => {
    const form = { delivery_fee: 1, delivery_base_fee: 1, delivery_per_km: 1, delivery_free_over: 0, delivery_minimum_order: 0, delivery_radius_km_raw: "", delivery_zone_description: "", delivery_commission_pct: 0, marketplace_commission_pct: 0, platform_delivery_enabled: false };
    const w = mount(AdminConsoleDeliveryPricingDrawer, {
      ...mountOpts,
      props: { open: true, saving: true, tenant: { name: "T" }, form },
    });
    const inputs = w.findAll("input");
    expect(inputs.length).toBeGreaterThanOrEqual(9);
    inputs.forEach((i) => expect(i.element.matches(":disabled")).toBe(true));
    const closeBtns = w.findAll("button").filter((b) => b.text() === "adminConsole.delivery.close");
    expect(closeBtns.length).toBe(2);
    closeBtns.forEach((b) => expect(b.element.matches(":disabled")).toBe(true));
    w.unmount();
  });
});

describe("heavy38a AdminDeliveryZones busy-lock", () => {
  const s = read("pages/AdminDeliveryZones.vue");
  it("form body is a fieldset disabled while saving", () => {
    expect(s).toMatch(/<fieldset class="mt-4 space-y-3[^"]*" :disabled="saving" :aria-busy="saving">/);
    expect(s).toMatch(/<\/fieldset>/);
  });
  it("draw-map click/drag/undo/clear guard saving", () => {
    expect(s).toMatch(/marker\.on\('dragend', \(\) => \{\s*if \(saving\.value\) \{ _syncDrawLayer\(\); return; \}/);
    expect(s).toMatch(/_drawMap\.on\('click', \(event\) => \{\s*if \(saving\.value\) return;/);
    expect(s).toMatch(/const undoDrawPoint = \(\) => \{\s*if \(saving\.value\) return;/);
    expect(s).toMatch(/const clearDrawPoints = \(\) => \{\s*if \(saving\.value\) return;/);
  });
});

describe("heavy38a StepDishes weight/pack validation", () => {
  const s = read("onboarding/StepDishes.vue");
  it("validateDishClient checks weight knobs against server bounds", () => {
    expect(s).toMatch(/dish\.selling_mode === "weight"/);
    expect(s).toMatch(/setRowError\(dish\.local_id, "unit_step", t\("stepDishes\.bulkPriceValueError"\)\)/);
    expect(s).toMatch(/setRowError\(dish\.local_id, "min_qty", t\("stepDishes\.bulkPriceValueError"\)\)/);
    expect(s).toMatch(/setRowError\(dish\.local_id, "weight_tolerance_pct", t\("stepDishes\.bulkPriceValueError"\)\)/);
  });
  it("validateDishClient checks pack knobs (whole, 1..9999, multiple)", () => {
    expect(s).toMatch(/setRowError\(dish\.local_id, "pack_min_qty", t\("stepDishes\.bulkPriceValueError"\)\)/);
    expect(s).toMatch(/setRowError\(dish\.local_id, "pack_step_qty", t\("stepDishes\.bulkPriceValueError"\)\)/);
  });
  it("quick weight inputs name their row errors", () => {
    expect(s).toMatch(/v-model\.number="quickDish\.unit_step"[\s\S]{0,340}?:aria-describedby="rowError\(quickDish, 'unit_step'\) \? 'step-dishes-quick-unit-step-error' : undefined"/);
    expect(s).toMatch(/id="step-dishes-quick-unit-step-error"[^>]*role="alert"/);
    expect(s).toMatch(/id="step-dishes-quick-min-qty-error"[^>]*role="alert"/);
    expect(s).toMatch(/id="step-dishes-quick-tolerance-error"[^>]*role="alert"/);
  });
  it("editor weight/pack inputs name their row errors", () => {
    expect(s).toMatch(/v-model\.number="editingDish\.unit_step"[\s\S]{0,340}?:aria-describedby="rowError\(editingDish, 'unit_step'\) \? `step-dishes-unit-step-error-\$\{editingDish\.local_id\}` : undefined"/);
    expect(s).toMatch(/v-model\.number="editingDish\.pack_min_qty"[\s\S]{0,340}?:aria-describedby="rowError\(editingDish, 'pack_min_qty'\) \? `step-dishes-pack-min-error-\$\{editingDish\.local_id\}` : undefined"/);
    expect(s).toMatch(/:id="`step-dishes-tolerance-error-\$\{editingDish\.local_id\}`"[^>]*role="alert"/);
  });
});

describe("heavy38a OwnerHome negative goal", () => {
  const s = read("pages/OwnerHome.vue");
  it("negative goal shows a field-associated error, not a silent no-op", () => {
    expect(s).toMatch(/const goalError = ref\(""\);/);
    expect(s).toMatch(/if \(val !== null && val < 0\) \{ goalError\.value = t\("walletCharge\.invalidAmount"\); return; \}/);
    expect(s).toMatch(/:aria-invalid="goalError \? 'true' : undefined"/);
    expect(s).toMatch(/:aria-describedby="goalError \? 'owner-home-goal-error' : undefined"/);
    expect(s).toMatch(/id="owner-home-goal-error"[^>]*role="alert"/);
    expect(s).toMatch(/@input="goalError = ''"/);
  });
});

describe("heavy38a Ride/SendPackage schedule min-w-0", () => {
  it.each(["pages/RidePage.vue", "pages/SendPackagePage.vue"])("%s date/time cells can shrink", (rel) => {
    const s = read(rel);
    const cells = s.match(/<div class="space-y-0\.5 min-w-0">/g) || [];
    expect(cells.length).toBeGreaterThanOrEqual(2);
    expect(s).toMatch(/v-model="scheduleDate"[\s\S]{0,260}?class="w-full min-w-0 /);
    expect(s).toMatch(/v-model="scheduleTime"[\s\S]{0,260}?class="w-full min-w-0 /);
  });
});
