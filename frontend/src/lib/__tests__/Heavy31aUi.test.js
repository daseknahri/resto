// Heavy31-A UI (24 Dec 2026) — residuals from heavy30-A:
// 1. Non-modal Escape-only surfaces (OwnerStaffChat panel, Menu
//    category/allergen sheets, RevenueBarChart tooltip, inline editors,
//    OwnerLayout settings menu, Language/Currency dropdowns): Escape
//    lived on the surface subtree, so it was dead once focus tabbed or
//    clicked outside, and the allergen sheet had no Escape/focus move
//    at all. NotificationBell's document Escape fired even under a
//    modal above it (double-close). All move to a stack-aware
//    useEscapeDismiss layer sharing the useFocusTrap stack: only the
//    topmost layer (modal or not) answers Escape, Tab is NOT trapped.
// 2. Waiter transfer/merge close-while-busy: Escape/backdrop/X/cancel
//    closed during the POST, nulling the source; the error landed in a
//    closed sheet, and reopening leaked busy/error into the next sheet
//    whose close the first POST then triggered. All close paths guard
//    on busy (settle-sheet precedent); same leak fixed in the grant
//    and admin-bonus dialogs (close during confirm/saving, where the
//    bonus path could charge a reopened target or crash on null).
// 3. Owner/admin form error association: promo/happy-hour drawers,
//    loyalty settings, grant-points and admin bonus/threshold errors
//    were banner-only. Client validation now names its field
//    (aria-invalid + aria-describedby to the banner) and focus moves
//    to the first invalid field; server errors stay banner-only.
/* eslint-disable vue/one-component-per-file -- escape-layer harness components */
import { describe, expect, it, vi } from "vitest";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { defineComponent, h, nextTick, ref } from "vue";
import { mount } from "@vue/test-utils";

vi.mock("../../composables/useI18n", () => ({
  useI18n: () => ({ t: (k) => k }),
}));

import { useEscapeDismiss, useFocusTrap } from "../../composables/useFocusTrap";

const root = resolve(__dirname, "../..");
const read = (rel) => readFileSync(resolve(root, rel), "utf8");
const esc = () =>
  document.dispatchEvent(
    new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true })
  );

describe("heavy31a useEscapeDismiss behaviour", () => {
  it("Escape from outside closes the non-modal layer; Tab is not trapped; closed layer inert", async () => {
    const open = ref(true);
    const onEscape = vi.fn(() => { open.value = false; });
    const Harness = defineComponent({
      setup() {
        useEscapeDismiss(open, onEscape);
        return () => h("div", [h("button", { id: "inside" }, "in")]);
      },
    });
    const w = mount(Harness, { attachTo: document.body });
    const outside = document.createElement("button");
    document.body.appendChild(outside);
    outside.focus();
    const tab = new KeyboardEvent("keydown", { key: "Tab", bubbles: true, cancelable: true });
    document.dispatchEvent(tab);
    expect(tab.defaultPrevented).toBe(false);
    expect(document.activeElement).toBe(outside);
    esc();
    expect(onEscape).toHaveBeenCalledTimes(1);
    await nextTick();
    esc();
    expect(onEscape).toHaveBeenCalledTimes(1);
    w.unmount();
    outside.remove();
    document.body.innerHTML = "";
  });

  it("modal above a non-modal layer answers Escape first, then the layer", async () => {
    const panelOpen = ref(true);
    const modalOpen = ref(true);
    const panelClose = vi.fn(() => { panelOpen.value = false; });
    const modalClose = vi.fn(() => { modalOpen.value = false; });
    const Harness = defineComponent({
      setup() {
        const dialogRef = ref(null);
        useEscapeDismiss(panelOpen, panelClose);
        useFocusTrap(dialogRef, modalOpen, { onEscape: modalClose });
        return () =>
          h("div", [
            h("div", { ref: dialogRef, role: "dialog" }, [h("button", "ok")]),
          ]);
      },
    });
    const w = mount(Harness, { attachTo: document.body });
    await nextTick(); await nextTick();
    esc();
    expect(modalClose).toHaveBeenCalledTimes(1);
    expect(panelClose).not.toHaveBeenCalled();
    await nextTick();
    esc();
    expect(panelClose).toHaveBeenCalledTimes(1);
    w.unmount();
    document.body.innerHTML = "";
  });

  it("unmount while open removes the layer", async () => {
    const onEscape = vi.fn();
    const Harness = defineComponent({
      setup() {
        useEscapeDismiss(ref(true), onEscape);
        return () => h("div", "x");
      },
    });
    const w = mount(Harness, { attachTo: document.body });
    w.unmount();
    esc();
    expect(onEscape).not.toHaveBeenCalled();
    document.body.innerHTML = "";
  });
});

describe("heavy31a non-modal surfaces use the shared Escape layer", () => {
  it.each([
    ["components/OwnerStaffChat.vue", /useEscapeDismiss\(isOpen, close\)/],
    ["components/RevenueBarChart.vue", /useEscapeDismiss\(\(\) => !!tooltip\.value, \(\) => \{ tooltip\.value = null; \}\)/],
    ["layouts/OwnerLayout.vue", /useEscapeDismiss\(settingsOpen, closeSettingsMenuByKey\)/],
    ["components/LanguageSwitcher.vue", /useEscapeDismiss\(open, closeMenu\)/],
    ["components/CurrencySelector.vue", /useEscapeDismiss\(open, closeMenu\)/],
    ["pages/OwnerCustomers.vue", /useEscapeDismiss\(\(\) => !!notesEditingId\.value, \(\) => cancelNotesEdit\(\)\)/],
    ["onboarding/StepDishes.vue", /useEscapeDismiss\(\(\) => inlinePriceEditId\.value !== null, \(\) => \{ inlinePriceEditId\.value = null; \}\)/],
    ["components/CustomerAccountProfile.vue", /useEscapeDismiss\(\(\) => props\.showEmailInput,/],
  ])("%s", (rel, re) => {
    const s = read(rel);
    expect(s).toMatch(re);
    expect(s).not.toContain("@keydown.esc");
    expect(s).not.toContain("@keydown.escape");
  });

  it("Menu category + allergen sheets: layer, trigger focus return, allergen focus-in", () => {
    const s = read("pages/Menu.vue");
    expect(s).toMatch(/useEscapeDismiss\(catSheetOpen, closeCatSheet\)/);
    expect(s).toMatch(/useEscapeDismiss\(allergenSheetOpen, closeAllergenSheet\)/);
    expect(s).toContain('ref="allergenSheetTriggerEl"');
    expect(s).toContain('ref="allergenSheetEl"');
    expect(s).toMatch(/watch\(allergenSheetOpen/);
    expect(s).not.toContain("@keydown.escape");
  });

  it("NotificationBell: trap onEscape, no document keydown double-close", () => {
    const s = read("components/NotificationBell.vue");
    expect(s).toMatch(/useFocusTrap\(inboxEl, open, \{ onEscape: \(\) => close\(\) \}\)/);
    expect(s).not.toContain('addEventListener("keydown"');
  });

  it("OwnerLayout settings menu keeps arrow navigation, drops subtree Escape", () => {
    const s = read("layouts/OwnerLayout.vue");
    expect(s).toContain('@keydown="navigateSettingsMenu"');
    expect(s).not.toContain("closeSettingsMenuByKey\" @keydown");
  });
});

describe("heavy31a waiter transfer/merge close-while-busy guard, all paths", () => {
  const s = read("pages/WaiterPage.vue");
  it("close functions guard on busy; submit success forces; open/submit re-entry guarded", () => {
    expect(s).toMatch(/const closeTransfer = \(force = false\) => \{ if \(transferBusy\.value && !force\) return;/);
    expect(s).toMatch(/const closeMerge = \(force = false\) => \{ if \(mergeBusy\.value && !force\) return;/);
    expect(s).toContain("closeTransfer(true)");
    expect(s).toContain("closeMerge(true)");
    expect(s).toMatch(/const openTransfer = \(order\) => \{\s*if \(transferBusy\.value\) return;/);
    expect(s).toMatch(/const openMerge = \(order\) => \{\s*if \(mergeBusy\.value\) return;/);
    expect(s).toMatch(/const submitTransfer = async \(\) => \{\s*if \(transferBusy\.value\) return;/);
    expect(s).toMatch(/const submitMerge = async \(\) => \{\s*if \(mergeBusy\.value\) return;/);
  });
  it("X/cancel disabled while busy, dialogs aria-busy, error announced", () => {
    expect(s).toContain(':aria-busy="transferBusy"');
    expect(s).toContain(':aria-busy="mergeBusy"');
    expect(s.match(/:disabled="transferBusy"/g)?.length).toBeGreaterThanOrEqual(3);
    expect(s.match(/:disabled="mergeBusy"/g)?.length).toBeGreaterThanOrEqual(3);
    expect(s).toMatch(/v-if="transferError"[^>]*role="alert"/);
    expect(s).toMatch(/v-if="mergeError"[^>]*role="alert"/);
  });
});

describe("heavy31a inline-editor save-in-flight guards", () => {
  it("notes: cancel/start guarded while saving, cancel button disabled", () => {
    const s = read("pages/OwnerCustomers.vue");
    expect(s).toMatch(/const cancelNotesEdit = \(force = false\) => \{\s*if \(notesSaving\.value && !force\) return;/);
    expect(s).toContain("cancelNotesEdit(true)");
    expect(s).toMatch(/const startEditingNotes = \(c\) => \{\s*if \(notesSaving\.value\) return;/);
    expect(s).toContain(':disabled="notesSaving"');
  });
  it("email: cancel guarded while saving in profile and parent", () => {
    const p = read("components/CustomerAccountProfile.vue");
    expect(p).toMatch(/if \(!props\.savingEmail\) emit\('cancel-email-input'\)/);
    expect(p).toContain(':disabled="savingEmail" @click="emit(\'cancel-email-input\')"');
    const s = read("pages/CustomerAccount.vue");
    expect(s).toMatch(/const cancelEmailInput = \(\) => \{\s*if \(savingEmail\.value\) return;/);
  });
});

describe("heavy31a owner/admin form error field association", () => {
  it("promo drawer: errorField prop, aria-invalid/describedby, focus to field", () => {
    const d = read("components/OwnerPromotionFormDrawer.vue");
    expect(d).toContain("errorField: { type: String, default: '' }");
    for (const f of ["name", "discount", "time", "date", "maxUses"]) {
      expect(d, f).toContain(`errorField === '${f}'`);
    }
    expect(d).toContain("owner-promo-form-error");
    expect(d).toMatch(/watch\(\(\) => props\.errorField/);
    const p = read("pages/OwnerPromotions.vue");
    expect(p).toContain(':error-field="drawerErrorField"');
    expect(p).toContain(':error-field="hhDrawerErrorField"');
    for (const f of ["name", "discount", "time", "date", "maxUses"]) {
      expect(p, f).toContain(`drawerErrorField.value = '${f}'`);
    }
  });

  it("happy-hour drawer: errorField prop incl. days group", () => {
    const d = read("components/OwnerHappyHourFormDrawer.vue");
    expect(d).toContain("errorField: { type: String, default: '' }");
    for (const f of ["name", "percent", "time", "days"]) {
      expect(d, f).toContain(`errorField === '${f}'`);
    }
    expect(d).toContain('id="hh-days"');
    expect(d).toMatch(/watch\(\(\) => props\.errorField/);
    const p = read("pages/OwnerPromotions.vue");
    for (const f of ["name", "percent", "time", "days"]) {
      expect(p, f).toContain(`hhDrawerErrorField.value = '${f}'`);
    }
  });

  it("loyalty: saveErrorField associates + focuses each validated field", () => {
    const s = read("pages/OwnerLoyalty.vue");
    expect(s).toContain('id="owner-loyalty-save-error"');
    for (const f of [
      "points_per_unit", "redeem_threshold", "points_value",
      "tier_threshold", "tier_multiplier",
      "first_order_bonus", "birthday_bonus",
    ]) {
      expect(s, f).toContain(`saveErrorField === '${f}'`);
      expect(s, f).toContain(`'${f}'`);
    }
    expect(s).toMatch(/aria-describedby="saveErrorField/);
  });

  it("grant points: delta association + close-while-loading guard (incl. confirm)", () => {
    const s = read("pages/OwnerCustomers.vue");
    expect(s).toContain("grantModal.errorField === 'delta'");
    expect(s).toContain("grant-points-error");
    expect(s).toMatch(/const closeGrantModal = \(\) => \{\s*if \(grantModal\.loading\) return;/);
    expect(s).toMatch(/grantModal\.loading = true;\s*const ok = await confirm/);
  });

  it("admin bonus + threshold: amount association + close-while-saving guard (incl. confirm)", () => {
    const s = read("pages/AdminWallet.vue");
    expect(s).toContain("bonusErrorField === 'amount'");
    expect(s).toContain('id="admin-wallet-bonus-error"');
    expect(s).toContain('id="admin-wallet-threshold-error"');
    expect(s).toMatch(/:aria-invalid="settingsError \? 'true' : undefined"/);
    expect(s).toMatch(/const closeBonus = \(\) => \{ if \(bonusSaving\.value\) return; bonusTarget\.value = null; \}/);
    expect(s).toMatch(/useFocusTrap\(bonusDialogRef, bonusTarget, \{ onEscape: \(\) => closeBonus\(\) \}\)/);
    expect(s).toMatch(/bonusSaving\.value = true;\s*const okBonus = await confirm/);
    expect(s).not.toContain('@click.self="bonusTarget = null"');
    expect(s).not.toContain('@click="bonusTarget = null"');
  });
});
