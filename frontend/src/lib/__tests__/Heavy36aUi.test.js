// Heavy36-A UI (24 Dec 2026) — fresh store-surface hunt after heavy35:
// 1. Cart page (tenant storefront, incl. Magic quote/WhatsApp lane) had
//    none of heavy35's marketplace busy guards: place-order re-entry
//    across the tip-confirm + stale-HH awaits (placingOrder only turned
//    on at the POST), WhatsApp/checkout/place cross-action while one
//    was in flight, and clear/steppers/remove/edit/remove-unavailable/
//    promo mutations live under an in-flight order/handoff (payload is
//    built after the awaits, so edits silently changed the order).
// 2. QuickAddSheet pack qty seeding: add-mode opened at qty 1 for a
//    pack-12 product (label/total wrong, add silently snapped to 12);
//    edit-mode clamped the seed at 99 (pack line 120 reopened at 99,
//    plain line 150 reopened at 99) although cart cap is 999 on-step.
// 3. OwnerOrders inline panels (reprice / correct-method / cancel-
//    reason / note-ETA) closed and edited while their POST was in
//    flight; success then closed whatever panel had been opened since,
//    and the note error was describedby-pointed at a missing id with
//    no role="alert".
// 4. StepDishes catalogue editor: group/variant/availability errors
//    rendered role="alert" text no input pointed at (group name/max,
//    group-option name/price/absolute/stock, flat variant absolute/
//    stock, availability times) — banner-only association residual.
import { describe, expect, it, vi, beforeEach } from "vitest";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { mount } from "@vue/test-utils";
import { setActivePinia, createPinia } from "pinia";

vi.mock("../../composables/useI18n", () => ({
  useI18n: () => ({ t: (k) => k, formatPrice: (v) => `$${Number(v).toFixed(2)}`, currentLocale: { value: "en" } }),
}));

import QuickAddSheet from "../../components/QuickAddSheet.vue";
import CartLineItem from "../../components/CartLineItem.vue";
import CartHeader from "../../components/CartHeader.vue";
import CartPromoCode from "../../components/CartPromoCode.vue";
import CartCheckoutButton from "../../components/CartCheckoutButton.vue";

const root = resolve(__dirname, "../..");
const read = (rel) => readFileSync(resolve(root, rel), "utf8");

const PACK_DISH = {
  slug: "detergent-5l", name: "Detergent 5L", price: 10, currency: "MAD",
  options: [], option_groups: [], pack_min_qty: 12, pack_step_qty: 12,
};
const PLAIN_DISH = { slug: "soap", name: "Soap", price: 3, currency: "MAD", options: [], option_groups: [] };

describe("heavy36a QuickAddSheet pack qty seeding (mounted)", () => {
  beforeEach(() => { setActivePinia(createPinia()); localStorage.clear(); document.body.innerHTML = ""; });

  it("add-mode pack product opens at pack minimum with matching total", () => {
    const w = mount(QuickAddSheet, { props: { dish: PACK_DISH, currency: "MAD" } });
    expect(w.text()).toContain("12");
    expect(w.find("button.ui-btn-primary").text()).toContain("$120.00");
    w.unmount();
  });

  it("edit-mode pack line 120 reopens at 120 and saves 120", async () => {
    const w = mount(QuickAddSheet, {
      props: { dish: PACK_DISH, currency: "MAD", mode: "edit", editKey: "k", initialQty: 120 },
    });
    expect(w.text()).toContain("120");
    await w.find("button.ui-btn-primary").trigger("click");
    expect(w.emitted("save")[0][0].line.qty).toBe(120);
    w.unmount();
  });

  it("edit-mode plain line 150 reopens at 150 (cart cap 999, not 99)", async () => {
    const w = mount(QuickAddSheet, {
      props: { dish: PLAIN_DISH, currency: "MAD", mode: "edit", editKey: "k", initialQty: 150 },
    });
    expect(w.text()).toContain("150");
    await w.find("button.ui-btn-primary").trigger("click");
    expect(w.emitted("save")[0][0].line.qty).toBe(150);
    w.unmount();
  });
});

describe("heavy36a cart controls disabled while busy (mounted)", () => {
  beforeEach(() => { setActivePinia(createPinia()); document.body.innerHTML = ""; });

  it("CartLineItem busy disables steppers/edit/remove", () => {
    const w = mount(CartLineItem, {
      props: {
        item: { key: "k", name: "Soap", price: 3, qty: 12 },
        editable: true, busy: true, formatPrice: (v) => `$${v}`,
      },
    });
    const buttons = w.findAll("button");
    expect(buttons.length).toBeGreaterThanOrEqual(4);
    buttons.forEach((b) => expect(b.attributes("disabled")).toBeDefined());
    w.unmount();
  });

  it("CartHeader busy disables clear", () => {
    const w = mount(CartHeader, { props: { hasItems: true, countLabel: "1", busy: true } });
    expect(w.find("button").attributes("disabled")).toBeDefined();
    w.unmount();
  });

  it("CartPromoCode busy disables remove and apply/input", () => {
    const applied = mount(CartPromoCode, {
      props: { promoApplied: { name: "P", promo_type: "percentage", discount_value: 10 }, busy: true },
    });
    expect(applied.find("button").attributes("disabled")).toBeDefined();
    applied.unmount();
    const open = mount(CartPromoCode, { props: { promoOpen: true, promoCode: "ABC", busy: true } });
    expect(open.find("input").attributes("disabled")).toBeDefined();
    open.findAll("button").forEach((b) => expect(b.attributes("disabled")).toBeDefined());
    open.unmount();
  });

  it("CartCheckoutButton honours parent disabled (cross-action busy)", () => {
    const w = mount(CartCheckoutButton, { props: { busy: false, disabled: true, label: "x" } });
    expect(w.find("button").attributes("disabled")).toBeDefined();
    w.unmount();
  });
});

describe("heavy36a Cart busy cross-guards + re-entry", () => {
  const s = read("pages/Cart.vue");
  it("single cartBusy across place/WhatsApp/checkout, CTAs cross-disabled", () => {
    expect(s).toMatch(/const cartBusy = computed\(\(\) => placingOrder\.value \|\| sendingWhatsapp\.value \|\| processingCheckout\.value\)/);
    expect(s).toMatch(/:disabled="cartBusy \|\| prepayShortfall/);
    expect(s).toMatch(/:disabled="cartBusy \|\| closedBlocksOrder/);
    expect(s).toMatch(/<CartCheckoutButton[\s\S]*?:disabled="cartBusy"/);
    expect(s).toMatch(/:aria-busy="cartBusy"/);
  });
  it("place wrapper holds placingOrder across tip/HH awaits; handoffs guard entry", () => {
    expect(s).toMatch(/const placeInAppOrder = async \(\) => \{\s*if \(cartBusy\.value\) return;\s*placingOrder\.value = true;\s*try \{ await placeInAppOrderInner\(\); \} finally \{ placingOrder\.value = false; \}/);
    expect(s).toMatch(/const openWhatsApp = async \(\) => \{\s*if \(cartBusy\.value\) return;/);
    expect(s).toMatch(/const startCheckout = async \(\) => \{\s*if \(cartBusy\.value\) return;/);
  });
  it("mutations guarded while busy (clear/steppers/remove/edit/promo/unavailable)", () => {
    expect(s).toMatch(/const clearCart = async \(\) => \{\s*if \(cartBusy\.value\) return;/);
    expect(s).toMatch(/if \(!ok \|\| cartBusy\.value\) return;/);
    expect(s).toMatch(/const decrementLine = \(key\) => \{ if \(!cartBusy\.value\) cart\.decrement\(key\); \}/);
    expect(s).toMatch(/const incrementLine = \(key\) => \{ if \(!cartBusy\.value\) cart\.increment\(key\); \}/);
    expect(s).toMatch(/const removeLine = \(key\) => \{ if \(!cartBusy\.value\) cart\.remove\(key\); \}/);
    expect(s).toMatch(/const openEditLine = async \(item\) => \{\s*if \(cartBusy\.value\) return;/);
    expect(s).toMatch(/const onEditLineSave = \(\{ oldKey, line \}\) => \{\s*if \(cartBusy\.value\) return;/);
    expect(s).toMatch(/const applyPromoCode = async \(\) => \{\s*if \(promoChecking\.value \|\| cartBusy\.value\) return;/);
    expect(s).toMatch(/const removePromoCode = \(\) => \{\s*if \(cartBusy\.value\) return;/);
    expect(s).toMatch(/const removeUnavailable = \(\) => \{\s*if \(cartBusy\.value \|\| !unavailableSlugs\.value\.length\) return;/);
    expect(s).toMatch(/:busy="cartBusy"/);
  });
});

describe("heavy36a OwnerOrders panels busy-close/edit", () => {
  const s = read("pages/OwnerOrders.vue");
  it("reprice panel close/input/checkbox disabled while busy; toggle guarded", () => {
    expect(s).toMatch(/const openReprice = \(o, item\) => \{[\s\S]{0,220}?if \(repricePanel\.value\?\.busy\) return;/);
    expect(s).toMatch(/v-model="repricePanel\.actualKg"[\s\S]*?:disabled="repricePanel\.busy"/);
    expect(s).toMatch(/v-model="repricePanel\.confirmed"[^>]*:disabled="repricePanel\.busy"/);
    expect(s).toMatch(/:disabled="repricePanel\.busy" @click="repricePanel = null"/);
    expect(s).toMatch(/if \(repricePanel\.value === panel\) repricePanel\.value = null;/);
  });
  it("correct-method panel close/methods disabled while correcting; toggle+submit guarded", () => {
    expect(s).toMatch(/const openCorrectMethod = \(o, p\) => \{[\s\S]{0,160}?if \(correctingPaymentId\.value != null\) return;/);
    expect(s).toMatch(/:disabled="correctingPaymentId === correctMethodPanel\.paymentId"[\s\S]*?@click="correctMethodPanel\.newMethod = method"/);
    expect(s).toMatch(/:disabled="correctingPaymentId === correctMethodPanel\.paymentId"[\s\S]*?@click="correctMethodPanel = null"/);
    expect(s).toMatch(/if \(!panel \|\| !panel\.newMethod \|\| correctingPaymentId\.value != null\) return;/);
    expect(s).toMatch(/if \(correctMethodPanel\.value === panel\) correctMethodPanel\.value = null;/);
  });
  it("cancel-reason panel close/codes/note disabled while cancelling; toggle+submit guarded", () => {
    expect(s).toMatch(/if \(cancellingOrderId\.value != null\) return;/);
    expect(s).toMatch(/:disabled="cancellingOrderId === o\.id"[\s\S]*?@click="cancelReasonPanel\.code = code"/);
    expect(s).toMatch(/v-model="cancelReasonPanel\.note"[\s\S]*?:disabled="cancellingOrderId === o\.id"/);
    expect(s).toMatch(/:disabled="cancellingOrderId === o\.id"[\s\S]*?@click="cancelReasonPanel = null"/);
    expect(s).toMatch(/if \(cancelReasonPanel\.value === panel\) cancelReasonPanel\.value = null;/);
  });
  it("note/ETA editor close/inputs disabled while saving; error association conditional + alert", () => {
    expect(s).toMatch(/v-model="editNote"[\s\S]*?:disabled="order\.updatingOrderId === o\.id"/);
    expect(s).toMatch(/:aria-describedby="noteError \? 'owner-orders-note-error' : undefined"/);
    expect(s).toMatch(/<p v-if="noteError" id="owner-orders-note-error"[^>]*role="alert"/);
    expect(s).toMatch(/:disabled="order\.updatingOrderId === o\.id" @click="editingId = null"/);
    expect(s).toMatch(/const openEdit = \(o\) => \{[\s\S]{0,200}?if \(order\.updatingOrderId != null\) return;/);
    expect(s).toMatch(/const saveNote = async \(o\) => \{\s*if \(order\.updatingOrderId != null\) return;/);
  });
});

describe("heavy36a StepDishes group/variant error association", () => {
  const s = read("onboarding/StepDishes.vue");
  it("group name/max and group-option name/price/absolute/stock name their errors", () => {
    expect(s).toMatch(/:aria-describedby="rowError\(editingDish, groupFieldKey\(group, 'name'\)\) \? `step-dishes-group-name-error-\$\{group\.local_id\}` : undefined"/);
    expect(s).toMatch(/:aria-describedby="rowError\(editingDish, groupFieldKey\(group, 'max_select'\)\) \? `step-dishes-group-max-error-\$\{group\.local_id\}` : undefined"/);
    expect(s).toMatch(/:aria-describedby="rowError\(editingDish, groupOptionFieldKey\(group, opt, 'name'\)\) \? `step-dishes-group-opt-name-error-\$\{opt\.local_id\}` : undefined"/);
    expect(s).toMatch(/:aria-describedby="rowError\(editingDish, groupOptionFieldKey\(group, opt, 'price_delta'\)\) \? `step-dishes-group-opt-price-error-\$\{opt\.local_id\}` : undefined"/);
    expect(s).toMatch(/:aria-describedby="rowError\(editingDish, groupOptionFieldKey\(group, opt, 'price_absolute'\)\) \? `step-dishes-group-opt-absolute-error-\$\{opt\.local_id\}` : undefined"/);
    expect(s).toMatch(/id="`step-dishes-group-opt-absolute-error-\$\{opt\.local_id\}`"| :id="`step-dishes-group-opt-absolute-error-\$\{opt\.local_id\}`"/);
  });
  it("flat variant absolute/stock and availability times name their errors", () => {
    expect(s).toMatch(/:aria-describedby="rowError\(editingDish, optionFieldKey\(option, 'price_absolute'\)\) \? `step-dishes-opt-absolute-error-\$\{option\.local_id\}` : undefined"/);
    expect(s).toMatch(/:aria-describedby="rowError\(editingDish, optionFieldKey\(option, 'stock_qty'\)\) \? `step-dishes-opt-stock-error-\$\{option\.local_id\}` : undefined"/);
    expect(s).toMatch(/v-model="editingDish\.availability_schedule\.time_start"[\s\S]*?:aria-describedby="rowError\(editingDish, 'availability_schedule'\) \? `step-dishes-availability-error-\$\{editingDish\.local_id\}` : undefined"/);
    expect(s).toMatch(/v-model="editingDish\.availability_schedule\.time_end"[\s\S]*?:aria-describedby="rowError\(editingDish, 'availability_schedule'\) \? `step-dishes-availability-error-\$\{editingDish\.local_id\}` : undefined"/);
  });
});
