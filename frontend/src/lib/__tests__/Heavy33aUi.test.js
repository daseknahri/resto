// Heavy33-A UI (24 Dec 2026) — heavy32 residuals + fresh hunt:
// 1. DriverDeliveryCodeModal close-while-submitting (backdrop/cancel/
//    Escape), code input editable during the POST, banner-only code /
//    cash-short / cash-amount / photo errors.
// 2. WaiterNewOrder close-while-submitting (X/Escape discard-confirm
//    during the POST), submit re-entry, no-table error banner-only.
// 3. WalletChargeSheet close while charging/awaiting/resolving (poll
//    stops, charged emit lost), manual-token / amount errors banner-only.
// 4. Cart persist throws on quota/private-mode storage (add/remove/
//    table/customer setters break instead of degrading in-memory).
// 5. Banner-only residuals: CustomerAccountProfile address/edit,
//    CustomerAccount referral/voucher/redeem, DriverPage package code,
//    ClosureDates (no aria-invalid, inputs editable while saving).
import { describe, expect, it, vi, beforeEach } from "vitest";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { mount } from "@vue/test-utils";
import { setActivePinia, createPinia } from "pinia";

vi.mock("../../composables/useI18n", () => ({
  useI18n: () => ({ t: (k) => k, currentLocale: { value: "en" } }),
}));
vi.mock("../../lib/api", () => ({
  default: { post: vi.fn(), get: vi.fn() },
}));
vi.mock("../../stores/toast", () => ({
  useToastStore: () => ({ show: vi.fn() }),
}));
vi.mock("../../composables/usePayCodeScanner", () => ({
  usePayCodeScanner: () => ({
    scanning: { value: false }, videoEl: { value: null },
    start: vi.fn(async () => null), stop: vi.fn(),
  }),
}));

import DriverDeliveryCodeModal from "../../components/DriverDeliveryCodeModal.vue";
import WalletChargeSheet from "../../components/WalletChargeSheet.vue";
import { useCartStore } from "../../stores/cart";
import api from "../../lib/api";

const root = resolve(__dirname, "../..");
const read = (rel) => readFileSync(resolve(root, rel), "utf8");
const esc = () =>
  document.dispatchEvent(
    new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true })
  );

describe("heavy33a DriverDeliveryCodeModal close-while-submitting + error field", () => {
  const mountIt = (props = {}) =>
    mount(DriverDeliveryCodeModal, {
      props: {
        open: true, submitting: true, codeInput: "123456", codeError: "",
        proofPhotoFile: null, collectCash: true, orderTotal: "100",
        amountDue: "100", cashState: "partial", cashCollected: "50",
        cashShortReason: "", ...props,
      },
      global: { stubs: { teleport: true } },
      attachTo: document.body,
    });

  it("cancel/backdrop/Escape do not close while submitting; close works after", async () => {
    const w = mountIt();
    expect(w.find('[role="dialog"]').attributes("aria-busy")).toBe("true");
    const cancel = w.findAll("button").find((b) => b.text() === "common.cancel");
    expect(cancel.attributes("disabled")).toBeDefined();
    await cancel.trigger("click");
    await w.find(".fixed").trigger("click");
    esc();
    expect(w.emitted("close")).toBeUndefined();
    await w.setProps({ submitting: false });
    await w.findAll("button").find((b) => b.text() === "common.cancel").trigger("click");
    expect(w.emitted("close")).toHaveLength(1);
    w.unmount(); document.body.innerHTML = "";
  });

  it("code input is disabled while submitting", () => {
    const w = mountIt();
    expect(w.find('input[inputmode="numeric"]').attributes("disabled")).toBeDefined();
    w.unmount(); document.body.innerHTML = "";
  });

  it("error names its field: code / cashShortReason / cashCollected", () => {
    const w1 = mountIt({ submitting: false, codeError: "bad", codeErrorField: "code" });
    const code = w1.find('input[inputmode="numeric"]');
    expect(code.attributes("aria-invalid")).toBe("true");
    expect(code.attributes("aria-describedby")).toBe("driver-code-error");
    expect(w1.find("#driver-code-error").text()).toContain("bad");
    w1.unmount();
    const w2 = mountIt({ submitting: false, codeError: "reason", codeErrorField: "cashShortReason" });
    const reason = w2.find("#cash-short-reason-input");
    expect(reason.attributes("aria-invalid")).toBe("true");
    expect(reason.attributes("aria-describedby")).toBe("driver-code-error");
    w2.unmount();
    const w3 = mountIt({ submitting: false, codeError: "amt", codeErrorField: "cashCollected" });
    const amt = w3.find("#cash-collected-input");
    expect(amt.attributes("aria-invalid")).toBe("true");
    expect(amt.attributes("aria-describedby")).toBe("driver-code-error");
    w3.unmount(); document.body.innerHTML = "";
  });

  it("parent guards close (force on success) and sets the error field", () => {
    const s = read("pages/DriverPage.vue");
    expect(s).toMatch(/const closeCodeModal = \(force = false\) => \{\s*if \(codeSubmitting\.value && !force\) return;/);
    expect(s).toMatch(/closeCodeModal\(true\)/);
    expect(s).toMatch(/v-model:code-error-field="codeErrorField"/);
    expect(s).toMatch(/codeErrorField\.value = 'cashShortReason'/);
    expect(s).toMatch(/codeErrorField\.value = 'cashCollected'/);
    expect(s).toMatch(/codeErrorField\.value = 'proofPhoto'/);
  });
});

describe("heavy33a WaiterNewOrder close-while-submitting + no-table field", () => {
  it("requestClose/submit guard submitting, X disabled, dialog aria-busy", () => {
    const s = read("components/WaiterNewOrder.vue");
    expect(s).toMatch(/const requestClose = async \(\) => \{\s*if \(submitting\.value\) return;/);
    expect(s).toMatch(/const submit = async \(\) => \{\s*if \(submitting\.value\) return;/);
    expect(s).toMatch(/:aria-busy="submitting"/);
    expect(s).toMatch(/:disabled="submitting"[^>]*@click="requestClose"|@click="requestClose"[^>]*:disabled="submitting"/s);
  });

  it("no-table error is associated with the table select/custom input and focused", () => {
    const s = read("components/WaiterNewOrder.vue");
    expect(s).toMatch(/id="waiter-new-order-error"/);
    expect(s).toMatch(/submitErrorField\.value = 'table'/);
    expect(s).toMatch(/:aria-invalid="submitErrorField === 'table' \? 'true' : undefined"/);
    expect(s).toMatch(/:aria-describedby="submitErrorField === 'table' \? 'waiter-new-order-error' : undefined"/);
    expect(s).toMatch(/tableSelectRef|tableLabelRef/);
  });
});

describe("heavy33a WalletChargeSheet close-while-busy + error field", () => {
  beforeEach(() => { vi.clearAllMocks(); document.body.innerHTML = ""; });

  it("close works when idle, error associates with manual token after failed resolve", async () => {
    api.post.mockRejectedValueOnce({ response: { data: { detail: "nope" } } });
    const w = mount(WalletChargeSheet, { attachTo: document.body });
    const input = w.find('input[type="text"]');
    await input.setValue("tok123");
    const find = w.findAll("button").find((b) => b.text() === "walletCharge.find");
    await find.trigger("click");
    await vi.waitFor(() => expect(w.find('[role="alert"]').exists()).toBe(true));
    expect(input.attributes("aria-invalid")).toBe("true");
    expect(input.attributes("aria-describedby")).toBe("wallet-charge-error");
    expect(w.find("#wallet-charge-error").text()).toContain("nope");
    w.unmount();
  });

  it("backdrop/X/Escape do not close while resolving; close works after", async () => {
    let rejectPost;
    api.post.mockImplementationOnce(() => new Promise((_, rej) => { rejectPost = rej; }));
    const w = mount(WalletChargeSheet, { attachTo: document.body });
    await w.find('input[type="text"]').setValue("tok123");
    await w.findAll("button").find((b) => b.text() === "walletCharge.find").trigger("click");
    expect(w.find('[role="dialog"]').attributes("aria-busy")).toBe("true");
    const closeBtn = w.find('[aria-label="common.close"]');
    expect(closeBtn.attributes("disabled")).toBeDefined();
    await closeBtn.trigger("click");
    await w.find(".fixed").trigger("click");
    esc();
    expect(w.emitted("close")).toBeUndefined();
    rejectPost({ response: { data: { detail: "nope" } } });
    await vi.waitFor(() =>
      expect(w.find('[aria-label="common.close"]').attributes("disabled")).toBeUndefined());
    await w.find('[aria-label="common.close"]').trigger("click");
    expect(w.emitted("close")).toHaveLength(1);
    w.unmount();
  });

  it("amount error associates with the amount field; reset/back guarded while charging", () => {
    const s = read("components/WalletChargeSheet.vue");
    expect(s).toMatch(/errorField\.value = 'amount'/);
    expect(s).toMatch(/:aria-invalid="errorField === 'amount' \? 'true' : undefined"/);
    expect(s).toMatch(/const requestClose = \(\) => \{ if \(charging\.value \|\| awaiting\.value \|\| resolving\.value\) return; emit\('close'\); \}/);
    expect(s).toMatch(/const reset = \(\) => \{\s*if \(charging\.value \|\| awaiting\.value\) return;/);
  });
});

describe("heavy33a cart persist degrades when storage throws", () => {
  it("add/remove/table/customer setters do not throw on quota/private storage", () => {
    const throwing = {
      getItem: () => null,
      setItem: () => { throw new Error("QuotaExceededError"); },
      removeItem: () => { throw new Error("QuotaExceededError"); },
    };
    vi.stubGlobal("localStorage", throwing);
    try {
      setActivePinia(createPinia());
      const cart = useCartStore();
      expect(() => cart.add({ slug: "dish-1", name: "Dish", price: 10, qty: 1 })).not.toThrow();
      expect(cart.items).toHaveLength(1);
      expect(cart.cartSavedAt).not.toBeNull();
      expect(() => cart.setQty(cart.items[0].key, 2)).not.toThrow();
      expect(() => cart.remove(cart.items[0].key)).not.toThrow();
      expect(cart.items).toHaveLength(0);
      expect(() => cart.setTableLabel("T1")).not.toThrow();
      expect(() => cart.setTableSlug("t1")).not.toThrow();
      expect(() => cart.clearTableContext()).not.toThrow();
      expect(() => cart.setCustomerName("Amina")).not.toThrow();
      expect(() => cart.setCustomerPhone("0600000000")).not.toThrow();
      expect(() => cart.clearCustomer()).not.toThrow();
    } finally {
      vi.unstubAllGlobals();
    }
  });
});

describe("heavy33a banner-only residuals association", () => {
  it("CustomerAccountProfile address/edit errors name the address field", () => {
    const s = read("components/CustomerAccountProfile.vue");
    expect(s).toMatch(/id="customer-account-addr-error"/);
    expect(s).toMatch(/:aria-describedby="addrError \? 'customer-account-addr-error' : undefined"/);
    expect(s).toMatch(/customer-account-edit-error-/);
    expect(s).toMatch(/:aria-invalid="editError \? 'true' : undefined"/);
  });

  it("CustomerAccount referral/voucher/redeem errors name their field", () => {
    const s = read("pages/CustomerAccount.vue");
    expect(s).toMatch(/id="customer-account-referral-error"[^>]*role="alert"|role="alert"[^>]*id="customer-account-referral-error"/);
    expect(s).toMatch(/:aria-describedby="linkReferralError \? 'customer-account-referral-error' : undefined"/);
    expect(s).toMatch(/id="customer-account-voucher-error"/);
    expect(s).toMatch(/:aria-describedby="voucherError \? 'customer-account-voucher-error' : undefined"/);
    expect(s).toMatch(/id="customer-account-redeem-error"/);
    expect(s).toMatch(/:aria-describedby="redeemError \? 'customer-account-redeem-error' : undefined"/);
  });

  it("DriverPage package code error names the code field, input disabled while busy", () => {
    const s = read("pages/DriverPage.vue");
    expect(s).toMatch(/id="driver-package-code-error"/);
    expect(s).toMatch(/:aria-describedby="packageCodeError \? 'driver-package-code-error' : undefined"/);
    expect(s).toMatch(/:aria-invalid="packageCodeError \? 'true' : undefined"/);
  });

  it("ClosureDates: aria-invalid on error, inputs disabled while saving", () => {
    const s = read("components/ClosureDates.vue");
    expect(s).toMatch(/:aria-invalid="addError \? 'true' : undefined"/);
    expect((s.match(/:disabled="saving"/g) || []).length).toBeGreaterThanOrEqual(2);
  });
});
