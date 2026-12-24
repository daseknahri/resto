// Heavy37-A UI (24 Dec 2026) — fresh hunt on heavy36 integrate a0472385:
// 1. DriverPage language-ask was the one aria-modal=true surface with
//    no focus trap / Escape / focus-in (2 modals, 1 trap in the file).
// 2. Cart form controls stayed editable while cartBusy (heavy36
//    residual): name/phone/fulfillment/schedule/address/tip/payment/
//    loyalty/auth/saved-address all live under an in-flight order,
//    and buildPayload() reads them after the tip/HH awaits.
// 3. StepDishes QuickDish bypassed validateDishClient entirely:
//    negative price/delta/stock, unnamed/duplicate variants and
//    unnamed groups (silently dropped) reached persist/close, with
//    no rendered row errors in the quick modal (heavy36 residual).
// 4. Store-A variant matrix: empty axes were toast-only (no field
//    association) and negative stock/price silently clamped to 0
//    (stock 0 = sold out) in variantMatrixRows.
// 5. Customer-rating busy-close/edit: Waiter modal backdrop/Escape/
//    cancel + score/note and Driver card Later + score/note stayed
//    live while the rating POST was in flight; failure then landed
//    with the surface closed and the retry lost.
// 6. OwnerHome daily-goal inline editor: cancel/clear stayed live
//    while saving, saveGoal had no re-entry guard (clear raced a
//    second POST), Escape was input-subtree only.
import { describe, expect, it, vi, beforeEach } from "vitest";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { mount } from "@vue/test-utils";

vi.mock("../../composables/useI18n", () => ({
  useI18n: () => ({ t: (k) => k, formatPrice: (v) => `$${Number(v).toFixed(2)}`, currentLocale: { value: "en" } }),
}));

import WaiterCustomerRatingForm from "../../components/WaiterCustomerRatingForm.vue";
import DriverRateCustomerModal from "../../components/DriverRateCustomerModal.vue";

const root = resolve(__dirname, "../..");
const read = (rel) => readFileSync(resolve(root, rel), "utf8");

describe("heavy37a rating forms locked while busy (mounted)", () => {
  beforeEach(() => { document.body.innerHTML = ""; });

  it("WaiterCustomerRatingForm busy disables stars, note and cancel", async () => {
    const w = mount(WaiterCustomerRatingForm, {
      props: { order: { order_number: 7 }, busy: true, score: 4, note: "x" },
    });
    const buttons = w.findAll("button");
    expect(buttons.length).toBeGreaterThanOrEqual(7);
    buttons.forEach((b) => expect(b.attributes("disabled")).toBeDefined());
    expect(w.find("input").attributes("disabled")).toBeDefined();
    await buttons[0].trigger("click");
    expect(w.emitted("update:score")).toBeUndefined();
    w.unmount();
  });

  it("DriverRateCustomerModal busy disables stars, note and Later", async () => {
    const w = mount(DriverRateCustomerModal, {
      props: { job: { order_number: 9 }, busy: true, score: 5, note: "y" },
    });
    const buttons = w.findAll("button");
    expect(buttons.length).toBeGreaterThanOrEqual(7);
    buttons.forEach((b) => expect(b.attributes("disabled")).toBeDefined());
    expect(w.find("input").attributes("disabled")).toBeDefined();
    expect(w.find("section").attributes("aria-busy")).toBe("true");
    w.unmount();
  });
});

describe("heavy37a DriverPage language-ask trap", () => {
  const s = read("pages/DriverPage.vue");
  it("lang-ask dialog has a ref and a stack-aware trap with Escape", () => {
    expect(s).toMatch(/ref="driverLangAskDialogRef"[^>]*role="dialog" aria-modal="true"/);
    expect(s).toMatch(/const driverLangAskDialogRef = ref\(null\);/);
    expect(s).toMatch(/useFocusTrap\(driverLangAskDialogRef, showDriverLangAsk, \{ onEscape: \(\) => \{ showDriverLangAsk\.value = false; \} \}\)/);
  });
});

describe("heavy37a Cart form locked while cartBusy", () => {
  const s = read("pages/Cart.vue");
  it("main grid is a fieldset disabled while busy (all form controls)", () => {
    expect(s).toMatch(/<fieldset\s+v-else\s+class="grid gap-3[^"]*"\s+:aria-busy="cartBusy"\s+:disabled="cartBusy"\s*>/);
    expect(s).toMatch(/<\/fieldset>/);
  });
  it("async/programmatic mutations guard cartBusy (entry + after awaits)", () => {
    expect(s).toMatch(/const setTipPercent = \(val\) => \{\s*if \(cartBusy\.value\) return;/);
    expect(s).toMatch(/const applySavedAddress = \(addr\) => \{\s*if \(cartBusy\.value\) return;/);
    expect(s).toMatch(/const deleteSavedAddress = async \(id\) => \{\s*if \(cartBusy\.value\) return;[\s\S]{0,220}?if \(!ok \|\| cartBusy\.value\) return;/);
    expect(s).toMatch(/const toggleExpressCheckout = \(\) => \{\s*if \(cartBusy\.value\) return;/);
    expect(s).toMatch(/const openInAppMapPicker = \(\) => \{\s*if \(cartBusy\.value\) return;/);
    expect(s).toMatch(/const applyMapSelection = \(\) => \{\s*if \(cartBusy\.value\) return;/);
    expect(s).toMatch(/const clearLocation = \(\) => \{\s*if \(cartBusy\.value\) return;/);
    expect(s).toMatch(/const useCurrentLocation = \(\) => \{\s*if \(cartBusy\.value\) return;/);
    expect(s).toMatch(/\(position\) => \{\s*if \(cartBusy\.value\) \{ locating\.value = false; return; \}/);
    expect(s).toMatch(/const pasteMapLink = async \(\) => \{\s*if \(cartBusy\.value\) return;[\s\S]{0,420}?if \(cartBusy\.value\) return;/);
  });
});

describe("heavy37a StepDishes QuickDish validation + row errors", () => {
  const s = read("onboarding/StepDishes.vue");
  it("quickAddDish runs the full client validation before pushing/persisting", () => {
    expect(s).toMatch(/if \(!validateDishClient\(quickDish\)\) \{[\s\S]{0,260}?return;\s*\}[\s\S]{0,400}?const row = normalize\(/);
  });
  it("quick price/variant/group inputs name their row errors", () => {
    expect(s).toMatch(/v-model\.number="quickDish\.price"[\s\S]{0,320}?:aria-describedby="rowError\(quickDish, 'price'\) \? 'step-dishes-quick-price-error' : undefined"/);
    expect(s).toMatch(/id="step-dishes-quick-price-error"[^>]*role="alert"/);
    expect(s).toMatch(/:aria-describedby="rowError\(quickDish, optionFieldKey\(option, 'name'\)\) \? `step-dishes-quick-opt-name-error-\$\{option\.local_id\}` : undefined"/);
    expect(s).toMatch(/:aria-describedby="rowError\(quickDish, optionFieldKey\(option, 'price_delta'\)\) \? `step-dishes-quick-opt-price-error-\$\{option\.local_id\}` : undefined"/);
    expect(s).toMatch(/:aria-describedby="rowError\(quickDish, optionFieldKey\(option, 'stock_qty'\)\) \? `step-dishes-quick-opt-stock-error-\$\{option\.local_id\}` : undefined"/);
    expect(s).toMatch(/:aria-describedby="rowError\(quickDish, groupFieldKey\(group, 'name'\)\) \? `step-dishes-quick-group-name-error-\$\{group\.local_id\}` : undefined"/);
    expect(s).toMatch(/:aria-describedby="rowError\(quickDish, groupOptionFieldKey\(group, opt, 'name'\)\) \? `step-dishes-quick-group-opt-name-error-\$\{opt\.local_id\}` : undefined"/);
    expect(s).toMatch(/:aria-describedby="rowError\(quickDish, groupOptionFieldKey\(group, opt, 'price_absolute'\)\) \? `step-dishes-quick-group-opt-absolute-error-\$\{opt\.local_id\}` : undefined"/);
  });
  it("quick category/name errors are role=alert like the editor's", () => {
    expect(s).toMatch(/id="step-dishes-quick-category-error" class="text-xs text-red-300" role="alert"/);
    expect(s).toMatch(/id="step-dishes-quick-name-error" class="text-xs text-red-300 mt-1" role="alert"/);
  });
});

describe("heavy37a StepDishes variant matrix field errors", () => {
  const s = read("onboarding/StepDishes.vue");
  it("matrix inputs name their errors; generate validates before clamping", () => {
    expect(s).toMatch(/const matrixErrors = reactive\(\{ sizes: "", colors: "", stockQty: "", priceAbsolute: "" \}\);/);
    expect(s).toMatch(/v-model\.trim="matrixForm\.sizes"[\s\S]{0,260}?:aria-describedby="matrixErrors\.sizes \? 'step-dishes-matrix-sizes-error' : undefined"/);
    expect(s).toMatch(/v-model\.number="matrixForm\.stockQty"[\s\S]{0,260}?:aria-describedby="matrixErrors\.stockQty \? 'step-dishes-matrix-stock-error' : undefined"/);
    expect(s).toMatch(/v-model\.number="matrixForm\.priceAbsolute"[\s\S]{0,260}?:aria-describedby="matrixErrors\.priceAbsolute \? 'step-dishes-matrix-price-error' : undefined"/);
    expect(s).toMatch(/id="step-dishes-matrix-sizes-error"[^>]*role="alert"/);
    expect(s).toMatch(/const generateVariantMatrix = \(dish\) => \{[\s\S]{0,900}?matrixErrors\.stockQty = t\("stepDishes\.variantStockInvalid"\)/);
    expect(s).toMatch(/matrixErrors\.priceAbsolute = t\("stepDishes\.extraPriceMin"\)/);
    expect(s).toMatch(/matrixErrors\.sizes = t\("stepDishes\.variantMatrixEmpty"\)/);
  });
});

describe("heavy37a rating busy-close guards (parents)", () => {
  it("WaiterPage rating backdrop/Escape/cancel route through a busy guard", () => {
    const s = read("pages/WaiterPage.vue");
    expect(s).toMatch(/@click\.self="requestCloseCustomerRating"/);
    expect(s).toMatch(/@close="requestCloseCustomerRating"/);
    expect(s).toMatch(/const requestCloseCustomerRating = \(\) => \{ if \(!submittingCustRating\.value\) ratingOrder\.value = null; \};/);
    expect(s).toMatch(/useFocusTrap\(ratingDialogRef, ratingOrder, \{ onEscape: \(\) => requestCloseCustomerRating\(\) \}\)/);
    expect(s).toMatch(/const openCustomerRating = \(order\) => \{\s*if \(submittingCustRating\.value\) return;/);
    expect(s).toMatch(/:aria-busy="submittingCustRating"/);
  });
  it("DriverPage rating Later/open guard while submitting", () => {
    const s = read("pages/DriverPage.vue");
    expect(s).toMatch(/@close="requestCloseCustomerRating"/);
    expect(s).toMatch(/const requestCloseCustomerRating = \(\) => \{ if \(!submittingRating\.value\) ratingJob\.value = null; \};/);
    expect(s).toMatch(/const openCustomerRating = \(job\) => \{\s*if \(submittingRating\.value\) return;/);
  });
});

describe("heavy37a OwnerHome goal editor busy/Escape", () => {
  const s = read("pages/OwnerHome.vue");
  it("cancel/clear disabled+guarded while saving; save re-entry guarded", () => {
    expect(s).toMatch(/:disabled="savingGoal" @click="editingGoal \? cancelGoalEdit\(\) : startGoalEdit\(\)"/);
    expect(s).toMatch(/:disabled="savingGoal" @click="clearGoal"/);
    expect(s).toMatch(/const cancelGoalEdit = \(\) => \{ if \(!savingGoal\.value\) editingGoal\.value = false; \};/);
    expect(s).toMatch(/const saveGoal = async \(\) => \{\s*if \(savingGoal\.value\) return;/);
    expect(s).toMatch(/const clearGoal = async \(\) => \{ if \(savingGoal\.value\) return;/);
  });
  it("Escape is stack-aware, not input-subtree only", () => {
    expect(s).toMatch(/import \{ useEscapeDismiss \} from "\.\.\/composables\/useFocusTrap";/);
    expect(s).toMatch(/useEscapeDismiss\(\(\) => editingGoal\.value, \(\) => cancelGoalEdit\(\)\);/);
    expect(s).not.toMatch(/@keyup\.escape="cancelGoalEdit"/);
  });
});
