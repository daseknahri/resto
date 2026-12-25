// Heavy43-A UI (25 Dec 2026) — residuals verified still real on heavy42
// integrate 6c0d5b13:
// 1. CustomerAuthModal: backdrop/X/Escape emitted close during OTP
//    request/verify/name-save (parent unmounts, then finishAuth emitted
//    authenticated after the user cancelled); skipName during saveName
//    double-emitted authenticated; back/resend ran during verify;
//    Enter re-entered requestOtp/verifyOtp (buttons disabled, keys not).
// 2. StepDishes saveAndNext: main-list rows stayed editable during the
//    page save and persistDish rememberSaved() snapshotted the CURRENT
//    dish at the end of its awaits — an edit made mid-flight (inline
//    price / toggle / bulk) was marked clean without ever being sent,
//    then "saved" toast + emit next. Availability toggle / editor save
//    also ran a concurrent persistDish for the same dish.
// 3. 86 boards (OwnerOrders/OwnerKitchen): close during a toggle PATCH,
//    reopen — fetch-on-open replaced the dish array (GET may predate the
//    PATCH), the toggle then mutated the OLD object, board showed
//    pre-toggle availability until the next fetch (display lag residual).
import { describe, expect, it, vi, beforeEach } from "vitest";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { mount, flushPromises } from "@vue/test-utils";
import { setActivePinia, createPinia } from "pinia";

const deferreds = [];
const defer = () => new Promise((res, rej) => deferreds.push({ res, rej }));
vi.mock("../../lib/api", () => ({
  extractApiErrorMessage: (err, fallback = "") => fallback,
  default: {
    get: vi.fn(() => Promise.resolve({ data: {} })),
    post: vi.fn(() => defer()),
    patch: vi.fn(() => defer()),
    delete: vi.fn(() => Promise.resolve({ data: {} })),
  },
}));
vi.mock("../../composables/useI18n", () => ({
  useI18n: () => ({ t: (k, p) => (p ? `${k}(${JSON.stringify(p)})` : k) }),
}));
vi.mock("../../components/AppIcon.vue", () => ({
  default: { name: "AppIcon", props: ["name"], template: '<span class="app-icon" />' },
}));

import api from "../../lib/api";
import CustomerAuthModal from "../../components/CustomerAuthModal.vue";

const root = resolve(__dirname, "../..");
const read = (rel) => readFileSync(resolve(root, rel), "utf8");

const mountModal = () =>
  mount(CustomerAuthModal, {
    global: { stubs: { Teleport: { template: "<slot />" } } },
  });
const btnByText = (w, text) =>
  w.findAll("button").find((b) => b.text().includes(text));

describe("heavy43-a CustomerAuthModal busy close / double auth", () => {
  beforeEach(() => {
    deferreds.length = 0;
    localStorage.clear();
    localStorage.setItem("kepoli.customer.welcomed", "1");
    setActivePinia(createPinia());
    vi.clearAllMocks();
    api.post.mockImplementation(() => defer());
    api.patch.mockImplementation(() => defer());
  });

  it("close during OTP verify does not emit close; auth completes once", async () => {
    const w = mountModal();
    await w.find('input[type="tel"]').setValue("0612345678");
    await btnByText(w, "customerAuth.sendCode").trigger("click");
    deferreds[0].res({ data: {} }); // OTP sent
    await flushPromises();
    const otp = w.find('input[maxlength="6"]');
    await otp.setValue("123456"); // auto-submit verify (deferred)
    await flushPromises();
    expect(deferreds.length).toBe(2);
    // User tries to cancel mid-verify: X button must not close.
    await btnByText(w, "common.close").trigger("click");
    expect(w.emitted("close")).toBeUndefined();
    deferreds[1].res({ data: { customer: { id: 7, name: "Sara" } } });
    await flushPromises();
    expect(w.emitted("authenticated")).toHaveLength(1);
    expect(w.emitted("close")).toHaveLength(1);
    w.unmount();
  });

  it("skip during name-save does not double-emit authenticated", async () => {
    const w = mountModal();
    await w.find('input[type="tel"]').setValue("0612345678");
    await btnByText(w, "customerAuth.sendCode").trigger("click");
    deferreds[0].res({ data: {} });
    await flushPromises();
    await w.find('input[maxlength="6"]').setValue("123456");
    await flushPromises();
    deferreds[1].res({ data: { customer: { id: 7, name: "" } } });
    await flushPromises();
    // setup step: type name, save (deferred patch), then tap skip
    const nameInput = w.find('input[autocomplete="name"]');
    await nameInput.setValue("Sara");
    await btnByText(w, "customerAuth.nameSetupSave").trigger("click");
    await flushPromises();
    expect(deferreds.length).toBe(3);
    await btnByText(w, "customerAuth.nameSetupSkip").trigger("click");
    expect(w.emitted("authenticated")).toBeUndefined();
    deferreds[2].res({ data: { customer: { id: 7, name: "Sara" } } });
    await flushPromises();
    expect(w.emitted("authenticated")).toHaveLength(1);
    w.unmount();
  });

  it("Enter does not re-enter requestOtp / verifyOtp while in flight", async () => {
    const w = mountModal();
    const phone = w.find('input[type="tel"]');
    await phone.setValue("0612345678");
    await phone.trigger("keydown.enter");
    await phone.trigger("keydown.enter");
    await flushPromises();
    expect(api.post).toHaveBeenCalledTimes(1);
    deferreds[0].res({ data: {} });
    await flushPromises();
    const otp = w.find('input[maxlength="6"]');
    await otp.setValue("123456"); // auto-submit
    await flushPromises();
    await otp.trigger("keydown.enter");
    await flushPromises();
    expect(api.post).toHaveBeenCalledTimes(2);
    deferreds[1].res({ data: { customer: { id: 7, name: "Sara" } } });
    await flushPromises();
    w.unmount();
  });

  it("back / resend are disabled while verifying", async () => {
    const w = mountModal();
    await w.find('input[type="tel"]').setValue("0612345678");
    await btnByText(w, "customerAuth.sendCode").trigger("click");
    deferreds[0].res({ data: {} });
    await flushPromises();
    await w.find('input[maxlength="6"]').setValue("123456");
    await flushPromises();
    expect(btnByText(w, "customerAuth.changePhone").attributes("disabled")).toBeDefined();
    deferreds[1].res({ data: { customer: { id: 7, name: "Sara" } } });
    await flushPromises();
    w.unmount();
  });
});

describe("heavy43-a StepDishes mid-save edits", () => {
  const src = read("onboarding/StepDishes.vue");
  it("persistDish baselines the sent state, not mid-flight edits", () => {
    expect(src).toContain("sentDish");
    expect(src).toMatch(/rememberSaved\(dish, sentDish\)|savedSnapshots\.set\(dish\.local_id, dishSnapshot\(sentDish\)\)/);
  });
  it("saveAndNext re-persists rows dirtied during the save before next", () => {
    expect(src).toMatch(/for \(let pass = 0; pass < \d+; pass\+\+\)/);
  });
  it("availability toggle / editor save do not race the page save", () => {
    expect(src).toMatch(/const toggleDishAvailability[\s\S]{0,600}if \(!dish\?\.id \|\| saving\.value/);
    expect(src).toMatch(/const saveDishNow[\s\S]{0,300}saving\.value/);
  });
});

describe("heavy43-a 86 board refetch vs toggle", () => {
  it("OwnerOrders fetch skips while toggle/bulk in flight; toggle applies by id", () => {
    const src = read("pages/OwnerOrders.vue");
    expect(src).toMatch(/orders86Fetch[\s\S]{0,300}orders86TogglingId\.value !== null/);
    expect(src).toContain("orders86Dishes.value.find((d) => d.id === dish.id)");
  });
  it("OwnerKitchen fetch skips while toggle in flight; toggle applies by id", () => {
    const src = read("pages/OwnerKitchen.vue");
    expect(src).toMatch(/fetch86Dishes[\s\S]{0,300}eightySixTogglingId\.value !== null/);
    expect(src).toContain("eightySixDishes.value.find((d) => d.id === dish.id)");
  });
});
