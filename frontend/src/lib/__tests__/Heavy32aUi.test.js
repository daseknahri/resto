// Heavy32-A UI (24 Dec 2026) — residuals from heavy31-A + fresh hunt:
// 1. Promo / happy-hour drawer close-while-submitting: backdrop/X/Escape
//    closed during the POST, the error landed in a closed drawer and a
//    reopened drawer inherited submitting/error. Same fresh class:
//    MenuPhotoImportDialog (close during extract/confirm, reopen reset
//    then the old request lands in the new session) and DriverCashoutModal
//    (close during the cash-out POST, error/success lands unseen).
// 2. Remaining admin/owner form error association: AdminCustomers
//    credit/profile, AdminDrivers payout, AdminRides fares, AdminWallet
//    voucher/fund, AdminFlashSales, AdminConsole delivery pricing,
//    OwnerStaff invite, OwnerPromotions winback/referral were banner-only.
//    Client validation now names its field (aria-invalid +
//    aria-describedby to the banner, focus to first invalid where the
//    form is a drawer/inline card); server errors stay banner-only.
// 3. SW denylist: office/archive/media file navigations (xlsx/docx/zip
//    variants/heic/webm/...) and bare /.well-known were answered with
//    the SPA shell.
import { describe, expect, it, vi } from "vitest";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { reactive } from "vue";
import { mount } from "@vue/test-utils";

vi.mock("../../composables/useI18n", () => ({
  useI18n: () => ({ t: (k) => k }),
}));
vi.mock("../../lib/api", () => ({ default: { post: vi.fn() } }));

import OwnerPromotionFormDrawer from "../../components/OwnerPromotionFormDrawer.vue";
import OwnerHappyHourFormDrawer from "../../components/OwnerHappyHourFormDrawer.vue";
import DriverCashoutModal from "../../components/DriverCashoutModal.vue";
import { NAVIGATION_DENYLIST } from "../swNavigationDenylist.js";

const root = resolve(__dirname, "../..");
const read = (rel) => readFileSync(resolve(root, rel), "utf8");
const esc = () =>
  document.dispatchEvent(
    new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true })
  );

const promoForm = () =>
  reactive({
    name: "", description: "", code: "", promo_type: "percentage",
    discount_value: "", min_order_amount: "0", days: [], time_start: "",
    time_end: "", active_from: "", active_until: "", max_uses: "",
    is_active: true,
  });
const hhForm = () =>
  reactive({
    name: "", percent_off: 20, start_time: "", end_time: "", days: [],
    category_ids: [], is_active: true,
  });

describe("heavy32a promo/HH drawer close-while-submitting", () => {
  it("promo drawer: X/backdrop/Escape do not close while submitting; close works after", async () => {
    const w = mount(OwnerPromotionFormDrawer, {
      props: {
        form: promoForm(), open: true, error: "", submitting: true,
        promoTypes: [], dayOptions: [],
      },
      global: { stubs: { teleport: true } },
      attachTo: document.body,
    });
    const closeBtn = w.find('[aria-label="common.close"]');
    expect(closeBtn.attributes("disabled")).toBeDefined();
    expect(w.find('[role="dialog"]').attributes("aria-busy")).toBe("true");
    await closeBtn.trigger("click");
    await w.find(".fixed").trigger("click");
    esc();
    expect(w.emitted("close")).toBeUndefined();
    await w.setProps({ submitting: false });
    await w.find('[aria-label="common.close"]').trigger("click");
    expect(w.emitted("close")).toHaveLength(1);
    w.unmount();
    document.body.innerHTML = "";
  });

  it("happy-hour drawer: X/backdrop/Escape do not close while submitting; close works after", async () => {
    const w = mount(OwnerHappyHourFormDrawer, {
      props: {
        form: hhForm(), open: true, error: "", submitting: true,
        dayOptions: [], categories: [],
      },
      global: { stubs: { teleport: true } },
      attachTo: document.body,
    });
    const closeBtn = w.find('[aria-label="common.close"]');
    expect(closeBtn.attributes("disabled")).toBeDefined();
    expect(w.find('[role="dialog"]').attributes("aria-busy")).toBe("true");
    await closeBtn.trigger("click");
    await w.find(".fixed").trigger("click");
    esc();
    expect(w.emitted("close")).toBeUndefined();
    await w.setProps({ submitting: false });
    esc();
    expect(w.emitted("close")).toHaveLength(1);
    w.unmount();
    document.body.innerHTML = "";
  });

  it("parent guards close/open/submit re-entry for both drawers", () => {
    const s = read("pages/OwnerPromotions.vue");
    expect(s).toMatch(/@close="closePromoDrawer"/);
    expect(s).toMatch(/@close="closeHHDrawer"/);
    expect(s).toMatch(/const closePromoDrawer = \(\) => \{ if \(submitting\.value\) return;/);
    expect(s).toMatch(/const closeHHDrawer = \(\) => \{ if \(hhSubmitting\.value\) return;/);
    expect(s).toMatch(/const submitForm = async \(\) => \{\s*if \(submitting\.value\) return;/);
    expect(s).toMatch(/const submitHHForm = async \(\) => \{\s*if \(hhSubmitting\.value\) return;/);
    expect(s).toMatch(/const openCreate = \(\) => \{\s*if \(submitting\.value\) return;/);
    expect(s).toMatch(/const openCreateHH = \(\) => \{\s*if \(hhSubmitting\.value\) return;/);
  });
});

describe("heavy32a fresh close-while-busy (photo import, driver cashout)", () => {
  it("MenuPhotoImportDialog close guards on extracting/confirming on every path", () => {
    const s = read("components/MenuPhotoImportDialog.vue");
    expect(s).toMatch(/const close = \(\) => \{ if \(extracting\.value \|\| confirming\.value\) return; emit\("close"\); \}/);
    expect(s).toMatch(/:disabled="extracting \|\| confirming"[^>]*@click="close"|@click="close"[^>]*:disabled="extracting \|\| confirming"/s);
    expect(s).toMatch(/:aria-busy="extracting \|\| confirming"/);
  });

  it("DriverCashoutModal: cancel/backdrop/Escape do not close while busy; close works after", async () => {
    const w = mount(DriverCashoutModal, {
      props: {
        open: true, busy: true, maxAmount: 100,
        fmtMoney: (v) => String(v), amount: "10", error: "",
      },
      global: { stubs: { teleport: true } },
      attachTo: document.body,
    });
    expect(w.find('[role="dialog"]').attributes("aria-busy")).toBe("true");
    const cancel = w.findAll("button").find((b) => b.text() === "common.cancel");
    expect(cancel.attributes("disabled")).toBeDefined();
    await cancel.trigger("click");
    await w.find(".fixed").trigger("click");
    esc();
    expect(w.emitted("close")).toBeUndefined();
    await w.setProps({ busy: false });
    await w.findAll("button").find((b) => b.text() === "common.cancel").trigger("click");
    expect(w.emitted("close")).toHaveLength(1);
    w.unmount();
    document.body.innerHTML = "";
  });

  it("DriverPage closeCashoutModal guards on busy (success path forces)", () => {
    const s = read("pages/DriverPage.vue");
    expect(s).toMatch(/const closeCashoutModal = \(force = false\) => \{\s*if \(busy\.value && !force\) return;/);
    expect(s).toMatch(/closeCashoutModal\(true\)/);
  });
});

describe("heavy32a admin/owner form error field association", () => {
  it("AdminCustomers credit amount + profile fields", () => {
    const s = read("pages/AdminCustomers.vue");
    expect(s).toMatch(/id="admin-customers-credit-error"[^>]*role="alert"|role="alert"[^>]*id="admin-customers-credit-error"/);
    expect(s).toMatch(/:aria-invalid="creditErrorField === 'amount' \? 'true' : undefined"/);
    expect(s).toMatch(/creditErrorField\.value = 'amount'/);
    expect(s).toMatch(/id="admin-customers-edit-error"/);
    expect(s).toMatch(/editErrorField\.value = name\.length > 80 \? 'name' : phone\.length > 30 \? 'phone' : 'email'/);
    for (const f of ["name", "phone", "email"]) {
      expect(s).toMatch(new RegExp(`:aria-invalid="editErrorField === '${f}' \\? 'true' : undefined"`));
    }
  });

  it("AdminDrivers payout amount", () => {
    const s = read("pages/AdminDrivers.vue");
    expect(s).toMatch(/id="admin-drivers-pay-error"/);
    expect(s).toMatch(/:aria-invalid="payErrorField === 'amount' \? 'true' : undefined"/);
    expect(s).toMatch(/payErrorField\.value = 'amount'/);
  });

  it("AdminRides fares name the invalid fare field", () => {
    const s = read("pages/AdminRides.vue");
    expect(s).toMatch(/id="admin-rides-fares-error"/);
    expect(s).toMatch(/faresErrorField\.value = k/);
    for (const f of ["ride_base_fare", "ride_per_km", "ride_per_minute", "ride_minimum_fare", "ride_commission_pct"]) {
      expect(s).toMatch(new RegExp(`:aria-invalid="faresErrorField === '${f}' \\? 'true' : undefined"`));
    }
  });

  it("AdminWallet voucher amount/expiry + fund restaurant/amount", () => {
    const s = read("pages/AdminWallet.vue");
    expect(s).toMatch(/id="admin-wallet-voucher-error"/);
    expect(s).toMatch(/voucherErrorField\.value = 'amount'/);
    expect(s).toMatch(/voucherErrorField\.value = 'expiry'/);
    expect(s).toMatch(/:aria-invalid="voucherErrorField === 'amount' \? 'true' : undefined"/);
    expect(s).toMatch(/:aria-invalid="voucherErrorField === 'expiry' \? 'true' : undefined"/);
    expect(s).toMatch(/id="admin-wallet-fund-error"/);
    expect(s).toMatch(/fundErrorField\.value = 'restaurant'/);
    expect(s).toMatch(/fundErrorField\.value = 'amount'/);
    expect(s).toMatch(/:aria-invalid="fundErrorField === 'restaurant' \? 'true' : undefined"/);
    expect(s).toMatch(/:aria-invalid="fundErrorField === 'amount' \? 'true' : undefined"/);
  });

  it("AdminFlashSales validation names its field", () => {
    const s = read("pages/AdminFlashSales.vue");
    expect(s).toMatch(/id="admin-flash-sales-error"/);
    for (const f of ["name", "discount", "from", "until", "maxRedemptions"]) {
      expect(s).toMatch(new RegExp(`:aria-invalid="createErrorField === '${f}' \\? 'true' : undefined"`));
    }
    expect(s).toMatch(/createErrorField\.value = error\.field/);
  });

  it("AdminConsole delivery pricing validation names its field in the drawer", () => {
    const page = read("pages/AdminConsole.vue");
    expect(page).toMatch(/:error-field="deliveryFormErrorField"/);
    expect(page).toMatch(/deliveryFormErrorField\.value = validationError\.field/);
    const drawer = read("components/AdminConsoleDeliveryPricingDrawer.vue");
    for (const f of ["delivery_fee", "delivery_base_fee", "delivery_per_km", "delivery_free_over", "delivery_minimum_order", "delivery_radius_km_raw", "delivery_commission_pct", "marketplace_commission_pct"]) {
      expect(drawer).toMatch(new RegExp(`:aria-invalid="errorField === '${f}' \\? 'true' : undefined"`));
    }
  });

  it("OwnerStaff invite name/email (incl. server email_taken/name codes)", () => {
    const s = read("pages/OwnerStaffPage.vue");
    expect(s).toMatch(/id="owner-staff-form-error"/);
    expect(s).toMatch(/:aria-invalid="formErrorField === 'name' \? 'true' : undefined"/);
    expect(s).toMatch(/:aria-invalid="formErrorField === 'email' \? 'true' : undefined"/);
    expect(s).toMatch(/formErrorField\.value = "email"/);
    expect(s).toMatch(/formErrorField\.value = "name"/);
  });

  it("OwnerPromotions winback weeks + referral points", () => {
    const page = read("pages/OwnerPromotions.vue");
    expect(page).toMatch(/:error-field="winbackErrorField"/);
    expect(page).toMatch(/:error-field="referralErrorField"/);
    expect(page).toMatch(/winbackErrorField\.value = 'weeks'/);
    expect(page).toMatch(/referralErrorField\.value = 'points'/);
    const winback = read("components/OwnerWinbackCard.vue");
    expect(winback).toMatch(/id="owner-winback-error"/);
    expect(winback).toMatch(/:aria-invalid="errorField === 'weeks' \? 'true' : undefined"/);
    const referral = read("components/OwnerReferralCard.vue");
    expect(referral).toMatch(/id="owner-referral-error"/);
    expect(referral).toMatch(/:aria-invalid="errorField === 'points' \? 'true' : undefined"/);
  });
});

describe("heavy32a SW navigation denylist", () => {
  const denied = (path) => NAVIGATION_DENYLIST.some((re) => re.test(path));
  it("denies office/archive/media files and bare .well-known", () => {
    for (const p of [
      "/export.xlsx", "/export.xls", "/doc.docx", "/doc.doc", "/deck.pptx",
      "/notes.odt", "/book.epub", "/backup.tar", "/backup.tgz",
      "/backup.rar", "/backup.7z", "/photo.heic", "/photo.tiff",
      "/photo.bmp", "/voice.m4a", "/voice.ogg", "/clip.webm",
      "/clip.avi", "/clip.mkv", "/.well-known", "/REPORT.XLSX",
    ]) expect(denied(p), p).toBe(true);
    for (const p of [
      "/admin-console", "/owner/orders", "/order/chez-hassan",
      "/blog/my-article", "/xlsx-guide", "/well-known-places",
    ]) expect(denied(p), p).toBe(false);
  });
});
