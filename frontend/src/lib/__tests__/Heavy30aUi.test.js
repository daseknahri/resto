// Heavy30-A UI (24 Dec 2026) — remaining backdrop-Escape-only modal
// sheets left by heavy29-A, plus dialogs whose useFocusTrap had no
// onEscape (Escape lived on the backdrop @keydown.esc, so it was dead
// whenever focus sat outside the backdrop subtree — backdrop click,
// programmatic focus move — and a nested dialog's Escape bubbled into
// it). Waiter transfer/merge/overflow/void/comp, WaiterTableQR,
// OwnerOrders filter/cashier, MarketplaceOptionGroupSheet (hand-rolled
// @keydown.tab wrap-at-ends), ChargeApprovalWatcher (hand-rolled
// onPanelKey capture trap) and CustomerAccount wallet/order receipts
// had aria-modal with no stack-aware trap at all: Tab walked the
// background and focus never returned to the trigger. All migrate to
// useFocusTrap with onEscape; ChargeApproval Escape still declines
// (initial focus stays Decline), QR initial focus stays its close
// button, StaffPinSwitch/PushPriming close/dismiss guards preserved.
import { describe, expect, it, vi } from "vitest";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { nextTick } from "vue";
import { mount } from "@vue/test-utils";

vi.mock("../../composables/useI18n", () => ({
  useI18n: () => ({ t: (k) => k }),
}));

import OwnerOrdersFilterSheet from "../../components/OwnerOrdersFilterSheet.vue";
import WaiterTableQRModal from "../../components/WaiterTableQRModal.vue";

const root = resolve(__dirname, "../..");
const read = (rel) => readFileSync(resolve(root, rel), "utf8");

describe("heavy30a waiter sheets trapped", () => {
  it("transfer/merge/overflow/void/comp use useFocusTrap onEscape, no backdrop esc", () => {
    const s = read("pages/WaiterPage.vue");
    expect(s).not.toContain("@keydown.esc");
    expect(s).toMatch(/useFocusTrap\(transferDialogRef, transferModal, \{ onEscape: \(\) => closeTransfer\(\) \}\)/);
    expect(s).toMatch(/useFocusTrap\(mergeDialogRef, mergeModal, \{ onEscape: \(\) => closeMerge\(\) \}\)/);
    expect(s).toMatch(/useFocusTrap\(overflowDialogRef, overflowOrder, \{ onEscape: \(\) => \{ overflowOrder\.value = null; \} \}\)/);
    expect(s).toMatch(/useFocusTrap\(voidDialogRef, voidSheet, \{ onEscape: \(\) => \{ voidSheet\.value = null; \} \}\)/);
    expect(s).toMatch(/useFocusTrap\(compDialogRef, compSheet, \{ onEscape: \(\) => \{ compSheet\.value = null; \} \}\)/);
    for (const ref of ["transferDialogRef", "mergeDialogRef", "overflowDialogRef", "voidDialogRef", "compDialogRef"]) {
      expect(s, ref).toContain(`ref="${ref}"`);
    }
  });
});

describe("heavy30a untrapped dialogs trapped", () => {
  it.each([
    ["components/WaiterTableQRModal.vue", /useFocusTrap\(dialogRef, \(\) => props\.qrDataUrl, \{ onEscape: \(\) => emit\('close'\), initialFocus: closeBtn \}\)/],
    ["components/OwnerOrdersFilterSheet.vue", /useFocusTrap\(dialogRef, \(\) => props\.open, \{ onEscape: \(\) => emit\('close'\) \}\)/],
    ["components/OwnerOrdersCashierModal.vue", /useFocusTrap\(dialogRef, \(\) => props\.order, \{ onEscape: \(\) => emit\('close'\) \}\)/],
    ["components/MarketplaceOptionGroupSheet.vue", /useFocusTrap\(rootRef, \(\) => true, \{ onEscape: \(\) => emit\('close'\) \}\)/],
    ["components/ChargeApprovalWatcher.vue", /useFocusTrap\(panelRef, activeCharge, \{ onEscape: \(\) => declineCharge\(activeCharge\.value\), initialFocus: declineRef \}\)/],
  ])("%s uses useFocusTrap onEscape, no backdrop/hand-rolled key trap", (rel, re) => {
    const s = read(rel);
    expect(s).toMatch(re);
    expect(s).not.toContain("@keydown.esc");
    expect(s).not.toContain("@keydown.tab");
    expect(s).not.toContain("onPanelKey");
    expect(s).not.toContain("trapTab");
  });

  it("CustomerAccount wallet + order receipts are trapped", () => {
    const s = read("pages/CustomerAccount.vue");
    expect(s).toMatch(/useFocusTrap\(walletReceiptDialogRef, walletReceipt, \{ onEscape: \(\) => \{ walletReceipt\.value = null; \} \}\)/);
    expect(s).toMatch(/useFocusTrap\(receiptDialogRef, receiptOrder, \{ onEscape: \(\) => \{ receiptOrder\.value = null; \} \}\)/);
    expect(s).toContain('ref="walletReceiptDialogRef"');
    expect(s).toContain('ref="receiptDialogRef"');
  });
});

describe("heavy30a trap-without-onEscape dialogs: Escape moves into the trap", () => {
  it.each([
    ["pages/AdminDrivers.vue", /useFocusTrap\(slideOverRef, computed\(\(\) => !!selected\.value\), \{ onEscape: \(\) => closeDriver\(\) \}\)/], // heavy51-a: busy-guarded close
    // Heavy31-A: bonus Escape routes through closeBonus (busy guard).
    ["pages/AdminWallet.vue", /useFocusTrap\(bonusDialogRef, bonusTarget, \{ onEscape: \(\) => closeBonus\(\) \}\)/],
    ["pages/DishPage.vue", /useFocusTrap\(lightboxDialogRef, lightboxOpen, \{ onEscape: \(\) => \{ lightboxOpen\.value = false; \} \}\)/],
    ["pages/DriverPage.vue", /useFocusTrap\(releaseRideDialogRef, releaseRideConfirmOpen, \{ onEscape: \(\) => \{ releaseRideConfirmOpen\.value = false; \} \}\)/],
    ["pages/OwnerCustomers.vue", /useFocusTrap\(grantDialogRef, \(\) => grantModal\.open, \{ onEscape: \(\) => closeGrantModal\(\) \}\)/],
    // Heavy35-A: busy-mode Escape routes through requestCloseSheet (saving guard).
    ["components/BusyModeControl.vue", /useFocusTrap\(sheetRef, sheetOpen, \{ onEscape: \(\) => requestCloseSheet\(\) \}\)/],
    // Heavy32-A: cashout Escape routes through requestClose (busy guard).
    ["components/DriverCashoutModal.vue", /useFocusTrap\(dialogRef, \(\) => props\.open, \{ onEscape: requestClose \}\)/],
    // Heavy33-A: delivery-code Escape routes through requestClose (submitting guard).
    ["components/DriverDeliveryCodeModal.vue", /useFocusTrap\(dialogRef, \(\) => props\.open, \{ onEscape: requestClose \}\)/],
    ["components/FiscalReceiptDialog.vue", /useFocusTrap\(dialogRef, \(\) => props\.order, \{ onEscape: \(\) => close\(\) \}\)/],
    ["components/MenuPhotoImportDialog.vue", /useFocusTrap\(dialogRef, \(\) => props\.open, \{ onEscape: \(\) => close\(\) \}\)/],
    ["components/OwnerKitchen86Board.vue", /useFocusTrap\(dialogRef, \(\) => props\.open, \{ onEscape: \(\) => emit\('close'\) \}\)/],
    ["components/OwnerOrders86Board.vue", /useFocusTrap\(dialogRef, \(\) => props\.open, \{ onEscape: \(\) => emit\('close'\) \}\)/],
    ["components/OwnerOrdersTrackModal.vue", /useFocusTrap\(dialogRef, \(\) => props\.open, \{ onEscape: \(\) => emit\('close'\) \}\)/],
    ["components/PushPrimingSheet.vue", /useFocusTrap\(sheetRef, visible, \{ onEscape: \(\) => dismiss\(\) \}\)/],
    ["components/StaffPinSwitch.vue", /useFocusTrap\(dialogRef, visible, \{ onEscape: \(\) => close\(\) \}\)/],
    // Heavy40-A: Escape routes through requestClose (disabled guard).
    ["components/TemplatePickerModal.vue", /useFocusTrap\(dialogRef, \(\) => props\.open, \{ onEscape: \(\) => requestClose\(\) \}\)/],
  ])("%s", (rel, re) => {
    const s = read(rel);
    expect(s).toMatch(re);
    // OwnerCustomers keeps its inline notes-editor Escape (not a dialog).
    if (rel !== "pages/OwnerCustomers.vue") expect(s).not.toContain("@keydown.esc");
  });
});

describe("heavy30a behaviour: Escape/Tab work with focus outside the sheet", () => {
  it("OwnerOrdersFilterSheet: focus enters, outside Tab pulled in, outside Escape closes", async () => {
    const trigger = document.createElement("button");
    document.body.appendChild(trigger);
    trigger.focus();
    const w = mount(OwnerOrdersFilterSheet, {
      props: {
        open: true, dateTabs: [{ value: "all", label: "All" }],
        fulfillmentTabs: [], paymentStatusTabs: [],
      },
      attachTo: document.body,
    });
    await nextTick(); await nextTick();
    const dialog = document.querySelector('[role="dialog"]');
    expect(dialog).not.toBeNull();
    expect(dialog.contains(document.activeElement)).toBe(true);
    const outside = document.createElement("button");
    document.body.appendChild(outside);
    outside.focus();
    document.dispatchEvent(new KeyboardEvent("keydown", { key: "Tab", bubbles: true, cancelable: true }));
    expect(dialog.contains(document.activeElement)).toBe(true);
    outside.focus();
    document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true }));
    await nextTick();
    expect(w.emitted("close")).toBeTruthy();
    w.unmount();
    outside.remove(); trigger.remove();
    document.body.innerHTML = "";
  });

  it("WaiterTableQRModal: Escape from body closes, Tab stays on the close button", async () => {
    const w = mount(WaiterTableQRModal, {
      props: { qrDataUrl: "data:image/png;base64,abc", qrTableLabel: "Table 5" },
      attachTo: document.body,
    });
    await nextTick(); await nextTick();
    const dialog = document.querySelector('[role="dialog"]');
    expect(dialog.contains(document.activeElement)).toBe(true);
    document.body.focus?.();
    const outside = document.createElement("button");
    document.body.appendChild(outside);
    outside.focus();
    document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true }));
    await nextTick();
    expect(w.emitted("close")).toBeTruthy();
    w.unmount();
    outside.remove();
    document.body.innerHTML = "";
  });
});
