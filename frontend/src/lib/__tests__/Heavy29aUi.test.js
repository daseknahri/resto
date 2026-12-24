// Heavy29-A UI (23 Dec 2026) — page-level hand-rolled focus traps and
// legacy Escape handlers left by heavy28-A. Each hand-rolled trap was
// wrap-at-ends-only (Tab from outside walked the background, hidden
// endpoints, no stack arbitration): a Confirm/Prompt over any of them
// fought the outer trap, and the legacy document/window Escape
// handlers (onboarding Step*, OwnerTables setup, Cart auth/map,
// CustomerLead) closed their dialog AND the composable dialog on top
// in one Escape press. All migrate to the stack-aware useFocusTrap
// with onEscape; DriverOffer Escape stays deliberately inert (never
// passes the offer) but now swallows the press as the topmost layer
// instead of letting a dialog underneath close. SW denylist also
// covers bare backend prefixes (/admin, /api), /.well-known/ and
// uppercase/download file extensions. AdminConsole delivery/live
// error banners describe their dialog; AdminDeliveryZones field
// errors no longer leave dangling aria-describedby ids when absent.
import { describe, expect, it, vi } from "vitest";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { nextTick } from "vue";
import { mount } from "@vue/test-utils";
import { NAVIGATION_DENYLIST } from "../swNavigationDenylist.js";

vi.mock("../../composables/useI18n", () => ({
  useI18n: () => ({ t: (k) => k }),
}));

import DriverOfferModal from "../../components/DriverOfferModal.vue";

const root = resolve(__dirname, "../..");
const read = (rel) => readFileSync(resolve(root, rel), "utf8");

describe("heavy29a hand-rolled traps migrated", () => {
  const migrated = [
    "components/CustomerAuthModal.vue",
    "components/DriverOfferModal.vue",
    "components/AdminConsoleLiveOrdersModal.vue",
    "components/AdminConsoleDryRunImportModal.vue",
    "components/AdminConsoleDeliveryPricingDrawer.vue",
    "pages/WaiterPage.vue",
    "pages/MarketplaceMenuPage.vue",
    "pages/Cart.vue",
    "pages/AdminDeliveryZones.vue",
    "pages/OwnerMenuBuilder.vue",
    "pages/CustomerLeadPage.vue",
  ];
  it.each(migrated)("%s uses useFocusTrap, no hand-rolled trap left", (rel) => {
    const s = read(rel);
    expect(s).toContain("useFocusTrap");
    expect(s).not.toMatch(
      /const (trapFocus|trapBillFocus|trapRatingFocus|trapSettleFocus|trapCheckoutFocus|trapMapFocus|trapFormFocus|trapImportFocus|trapLeadFocus|FOCUSABLE\w*)\b/,
    );
    expect(s).not.toMatch(/addEventListener\(['"]keydown['"]/);
  });

  it("each migrated dialog closes (or deliberately does not) via trap onEscape", () => {
    expect(read("components/CustomerAuthModal.vue")).toMatch(/onEscape: \(\) => emit\('close'\)/);
    expect(read("components/AdminConsoleLiveOrdersModal.vue")).toMatch(/onEscape: \(\) => emit\("close"\)/);
    // Heavy35-A: dry-run Escape routes through requestCancel (applying guard).
    expect(read("components/AdminConsoleDryRunImportModal.vue")).toMatch(/onEscape: \(\) => requestCancel\(\)/);
    expect(read("components/AdminConsoleDeliveryPricingDrawer.vue")).toMatch(/onEscape: \(\) => emit\('close'\)/);
    const waiter = read("pages/WaiterPage.vue");
    expect(waiter).toMatch(/useFocusTrap\(billDialogRef/);
    expect(waiter).toMatch(/useFocusTrap\(ratingDialogRef/);
    expect(waiter).toMatch(/useFocusTrap\(settleDialogRef[\s\S]*?settleBusy/);
    expect(read("pages/MarketplaceMenuPage.vue")).toMatch(/useFocusTrap\(checkoutDialogRef[\s\S]*?checkoutOpen\.value = false/);
    expect(read("pages/Cart.vue")).toMatch(/useFocusTrap\(mapDialogRef[\s\S]*?closeMapModal/);
    expect(read("pages/AdminDeliveryZones.vue")).toMatch(/useFocusTrap\(formDialogRef[\s\S]*?closeForm/);
    const builder = read("pages/OwnerMenuBuilder.vue");
    expect(builder).toMatch(/useFocusTrap\(importDialogRef[\s\S]*?closeImport/);
    expect(builder).toMatch(/initialFocus: importCloseBtnRef/);
    expect(read("pages/CustomerLeadPage.vue")).toMatch(/useFocusTrap\(leadDialogRef[\s\S]*?closeLeadModal/);
    // DriverOffer: Escape inert on purpose — swallowed, never a pass.
    expect(read("components/DriverOfferModal.vue")).toMatch(/onEscape: \(\) => \{\}/);
  });

  it("legacy double-Escape handlers are gone (onboarding/OwnerTables/Cart/CustomerLead)", () => {
    for (const rel of [
      "onboarding/StepDishes.vue",
      "onboarding/StepCategories.vue",
      "onboarding/StepSuperCategories.vue",
    ]) {
      const s = read(rel);
      expect(s, rel).not.toContain("onModalEscape");
      expect(s, rel).toMatch(/useFocusTrap\([^)]*\{ onEscape:/);
    }
    // StepDishes CSV import dialog gains a trap too (was backdrop-esc only).
    expect(read("onboarding/StepDishes.vue")).toMatch(/useFocusTrap\(csvImportDialogRef/);
    const tables = read("pages/OwnerTables.vue");
    expect(tables).not.toContain("onSetupEscape");
    expect(tables).toMatch(/useFocusTrap\(setupDialogRef, setupOpen, \{ onEscape:/);
    expect(read("pages/Cart.vue")).not.toContain("handleEscapeKey");
    expect(read("pages/CustomerLeadPage.vue")).not.toMatch(/const onEscape =/);
  });
});

describe("heavy29a DriverOfferModal Escape stays inert", () => {
  it("Escape neither passes nor accepts; Tab wraps inside the takeover", async () => {
    const offer = {
      id: 7, driver_payout: "18.50", restaurant_name: "Chez Karim",
      delivery_address: "10 Rue X", distance_km: 3.2, distance_to_pickup_km: 1.1,
      items_count: 4, collect_cash: false, order_total: "60.00",
      offer_expires_at: "2026-06-21T12:00:30Z",
    };
    const w = mount(DriverOfferModal, {
      props: { offer, secondsLeft: 20, totalSeconds: 30, fmtMoney: (v) => `$${v}` },
      attachTo: document.body,
    });
    await nextTick(); await nextTick();
    const dialog = document.querySelector('[role="dialog"]');
    expect(dialog).not.toBeNull();
    expect(dialog.contains(document.activeElement)).toBe(true);
    document.dispatchEvent(
      new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true }),
    );
    await nextTick();
    expect(w.emitted("pass")).toBeUndefined();
    expect(w.emitted("accept")).toBeUndefined();
    // Focus outside (backdrop click / programmatic) is pulled back in.
    const outside = document.createElement("button");
    document.body.appendChild(outside);
    outside.focus();
    document.dispatchEvent(
      new KeyboardEvent("keydown", { key: "Tab", bubbles: true, cancelable: true }),
    );
    expect(dialog.contains(document.activeElement)).toBe(true);
    outside.remove();
    w.unmount();
    document.body.innerHTML = "";
  });
});

describe("heavy29a SW navigation denylist", () => {
  const denied = (path) => NAVIGATION_DENYLIST.some((re) => re.test(path));
  it("denies bare prefixes, well-known and download/uppercase files", () => {
    for (const p of [
      "/admin", "/api", "/media", "/static", "/api-auth",
      "/.well-known/assetlinks.json", "/.well-known/apple-app-site-association",
      "/receipt.PDF", "/export.csv", "/backup.zip", "/photo.JPG",
    ]) expect(denied(p), p).toBe(true);
    for (const p of [
      "/admin-console", "/administrator", "/apiary", "/media-kit",
      "/owner/orders", "/order/chez-hassan", "/blog/my-article",
    ]) expect(denied(p), p).toBe(false);
  });
});

describe("heavy29a form error association", () => {
  it("AdminConsole delivery/live dialogs are described by their error banner", () => {
    const delivery = read("components/AdminConsoleDeliveryPricingDrawer.vue");
    expect(delivery).toMatch(/:aria-describedby="error \? 'admin-delivery-error' : undefined"/);
    expect(delivery).toMatch(/id="admin-delivery-error"[^>]*role="alert"|role="alert"[^>]*id="admin-delivery-error"/);
    const live = read("components/AdminConsoleLiveOrdersModal.vue");
    expect(live).toMatch(/:aria-describedby="error \? 'admin-live-orders-error' : undefined"/);
    expect(live).toMatch(/id="admin-live-orders-error"[^>]*role="alert"|role="alert"[^>]*id="admin-live-orders-error"/);
  });

  it("AdminDeliveryZones describedby ids exist only while their error does", () => {
    const s = read("pages/AdminDeliveryZones.vue");
    expect(s).not.toMatch(/^\s+aria-describedby="admin-zones-/m);
    expect(s).toMatch(/:aria-describedby="centerError \? 'admin-zones-center-error' : undefined"/);
    expect(s).toMatch(/:aria-describedby="radiusError \? 'admin-zones-radius-error' : undefined"/);
    expect(s).toMatch(/:aria-describedby="polygonError \? 'admin-zones-polygon-error' : undefined"/);
    expect(s).toMatch(/:aria-describedby="feeTiersError \? 'admin-zones-fee-tiers-error' : undefined"/);
  });
});
