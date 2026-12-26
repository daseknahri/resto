// Heavy56-A UI (26 Dec 2026) — fresh areas not covered by heavy49-55-A:
// Forgot/Reset password double submit, SecuritySettings (MFA) re-entry +
// cancel-during-flight, NotificationBell stale poll (sign-out / inbox
// update / identity switch), StaffPinSwitch stale candidates + submit
// identity capture, CustomerAuthModal Google busy lock.
import { describe, expect, it, vi, beforeEach, afterEach } from "vitest";
import { mount, shallowMount, flushPromises } from "@vue/test-utils";
import { setActivePinia, createPinia } from "pinia";

const getQ = [];
const postQ = [];
const defer = (q, entry) => new Promise((res, rej) => q.push({ ...entry, res, rej }));
vi.mock("../../lib/api", () => ({
  extractApiErrorMessage: (err, fallback = "") => fallback,
  default: {
    get: vi.fn((url, opts) => defer(getQ, { url, opts })),
    post: vi.fn((url, body) => defer(postQ, { url, body })),
    patch: vi.fn((url, body) => defer(postQ, { url, body })),
    put: vi.fn((url, body) => defer(postQ, { url, body })),
    delete: vi.fn((url) => defer(postQ, { url })),
  },
}));
vi.mock("../../composables/useI18n", () => ({
  useI18n: () => ({
    t: (k, p) => (p ? `${k}(${JSON.stringify(p)})` : k),
    formatPrice: (n) => `${Number(n).toFixed(2)} MAD`,
    formatNumber: (v) => String(v),
    formatDateTime: () => "",
    currentLocale: { value: "en" },
  }),
}));
const { routeState, routerSpies, toastShow } = vi.hoisted(() => ({
  routeState: { params: {}, query: {}, path: "/forgot-password" },
  routerSpies: { push: vi.fn(), replace: vi.fn() },
  toastShow: vi.fn(),
}));
vi.mock("vue-router", () => ({
  RouterLink: { name: "RouterLink", props: ["to"], template: "<a><slot /></a>" },
  useRoute: () => routeState,
  useRouter: () => routerSpies,
}));
vi.mock("../../stores/session", () => ({
  useSessionStore: () => ({ fetchSession: vi.fn().mockResolvedValue() }),
}));
vi.mock("../../stores/toast", () => ({
  useToastStore: () => ({ show: toastShow }),
}));
vi.mock("../../components/NotificationInbox.vue", () => ({
  default: {
    name: "NotificationInbox",
    emits: ["update-unread", "close"],
    template: '<button class="inbox-mark-read" @click="$emit(\'update-unread\', 0)">read</button>',
  },
}));

import ForgotPassword from "../../pages/ForgotPassword.vue";
import ResetPassword from "../../pages/ResetPassword.vue";
import SecuritySettings from "../../components/SecuritySettings.vue";
import NotificationBell from "../../components/NotificationBell.vue";
import StaffPinSwitch from "../../components/StaffPinSwitch.vue";
import CustomerAuthModal from "../../components/CustomerAuthModal.vue";
import { useCustomerStore } from "../../stores/customer";

let wrappers = [];
const track = (w) => { wrappers.push(w); return w; };
const stubs = {
  Teleport: { template: "<slot />" },
  Transition: { template: "<slot />" },
  RouterLink: { template: "<a><slot /></a>" },
  AppIcon: { template: "<i />" },
};
const gets = (frag) => getQ.filter((e) => e.url.includes(frag));
const posts = (frag) => postQ.filter((e) => e.url.includes(frag));
const btn = (w, text) => w.findAll("button").filter((b) => b.text().trim() === text)[0];

beforeEach(() => {
  getQ.length = 0; postQ.length = 0;
  document.body.innerHTML = "";
  localStorage.clear();
  setActivePinia(createPinia());
  vi.clearAllMocks();
  routerSpies.push = vi.fn(); routerSpies.replace = vi.fn();
  routeState.params = {}; routeState.query = {};
});
afterEach(() => {
  wrappers.forEach((w) => w.unmount()); wrappers = [];
  vi.restoreAllMocks();
  vi.useRealTimers();
});

// ── ForgotPassword ────────────────────────────────────────────────────
describe("Heavy56a ForgotPassword double submit", () => {
  it("Enter-repeat submit posts once only", async () => {
    const w = track(shallowMount(ForgotPassword, { global: { stubs } }));
    await w.find("input").setValue("owner@example.com");
    const p1 = w.vm.submit();
    const p2 = w.vm.submit();
    await flushPromises();
    expect(posts("/password-reset/request/").length).toBe(1);
    posts("/password-reset/request/")[0].res({ data: {} });
    await Promise.all([p1, p2]);
    await flushPromises();
    expect(w.text()).toContain("forgotPassword.successFallback");
  });

  it("identifier field busy-disables while submitting", async () => {
    const w = track(shallowMount(ForgotPassword, { global: { stubs } }));
    await w.find("input").setValue("owner@example.com");
    const p = w.vm.submit();
    await flushPromises();
    expect(w.find("input").element.disabled).toBe(true);
    posts("/password-reset/request/")[0].res({ data: {} });
    await p;
    await flushPromises();
    expect(w.find("input").element.disabled).toBe(false);
  });
});

// ── ResetPassword ─────────────────────────────────────────────────────
describe("Heavy56a ResetPassword double submit", () => {
  const mountReset = async () => {
    const w = track(shallowMount(ResetPassword, { global: { stubs } }));
    const inputs = w.findAll("input");
    await inputs[0].setValue("tok-1");
    await inputs[1].setValue("password-1");
    await inputs[2].setValue("password-1");
    return w;
  };

  it("Enter-repeat submit posts once (second cannot error token-used over success)", async () => {
    const w = await mountReset();
    const p1 = w.vm.submit();
    const p2 = w.vm.submit();
    await flushPromises();
    expect(posts("/password-reset/confirm/").length).toBe(1);
    posts("/password-reset/confirm/")[0].res({ data: {} });
    await Promise.all([p1, p2]);
    await flushPromises();
    expect(w.text()).toContain("resetPassword.successFallback");
  });

  it("token/password/confirm fields busy-disable while submitting", async () => {
    const w = await mountReset();
    const p = w.vm.submit();
    await flushPromises();
    for (const input of w.findAll("input")) expect(input.element.disabled).toBe(true);
    posts("/password-reset/confirm/")[0].res({ data: {} });
    await p;
  });
});

// ── SecuritySettings (MFA) ────────────────────────────────────────────
describe("Heavy56a SecuritySettings re-entry / cancel races", () => {
  const mountSecurity = async (enrolled) => {
    const w = track(mount(SecuritySettings, { global: { stubs } }));
    gets("/mfa/status/")[0].res({ data: { enrolled } });
    await flushPromises();
    return w;
  };

  it("startSetup re-entry posts once; password field busy-disables", async () => {
    const w = await mountSecurity(false);
    await w.find("input[type='password']").setValue("current-pw");
    const p1 = w.vm.startSetup();
    const p2 = w.vm.startSetup();
    await flushPromises();
    expect(posts("/mfa/setup/").length).toBe(1);
    expect(w.find("input[type='password']").element.disabled).toBe(true);
    posts("/mfa/setup/")[0].res({ data: { secret: "S3CRET", provisioning_uri: "" } });
    await Promise.all([p1, p2]);
    await flushPromises();
    expect(w.text()).toContain("mfa.scanTitle");
  });

  it("setup password cannot be edited during flight and is cleared on success", async () => {
    const w = await mountSecurity(false);
    await w.find("input[type='password']").setValue("current-pw");
    const p = w.vm.startSetup();
    await flushPromises();
    // busy-disabled: no edit can land under the in-flight POST, and
    // the completion clears exactly the submitted password
    expect(w.find("input[type='password']").element.disabled).toBe(true);
    posts("/mfa/setup/")[0].res({ data: { secret: "S3CRET", provisioning_uri: "" } });
    await p;
    await flushPromises();
    expect(w.vm.setupPassword).toBe("");
    expect(w.text()).toContain("mfa.scanTitle");
  });

  it("confirmSetup re-entry posts once; cancel during confirm is blocked", async () => {
    const w = await mountSecurity(false);
    await w.find("input[type='password']").setValue("current-pw");
    const pSetup = w.vm.startSetup();
    await flushPromises();
    posts("/mfa/setup/")[0].res({ data: { secret: "S3CRET", provisioning_uri: "" } });
    await pSetup;
    await flushPromises();
    await w.find("input[autocomplete='one-time-code']").setValue("123456");
    const p1 = w.vm.confirmSetup();
    const p2 = w.vm.confirmSetup();
    await flushPromises();
    expect(posts("/mfa/confirm/").length).toBe(1);
    expect(w.find("input[autocomplete='one-time-code']").element.disabled).toBe(true);
    // cancel while the confirm POST is in flight must not abandon the
    // step (its success would resurrect backup codes over idle)
    await btn(w, "common.cancel").trigger("click");
    await flushPromises();
    expect(w.text()).toContain("mfa.scanTitle");
    posts("/mfa/confirm/")[0].res({ data: { backup_codes: ["AAAA-BBBB"] } });
    await Promise.all([p1, p2]);
    await flushPromises();
    expect(w.text()).toContain("mfa.backupCodesTitle");
    expect(w.text()).toContain("AAAA-BBBB");
  });

  it("confirmDisable re-entry posts once; cancel during disable is blocked", async () => {
    const w = await mountSecurity(true);
    await btn(w, "mfa.disableBtn").trigger("click");
    await flushPromises();
    await w.find("input[type='password']").setValue("current-pw");
    const p1 = w.vm.confirmDisable();
    const p2 = w.vm.confirmDisable();
    await flushPromises();
    expect(posts("/mfa/disable/").length).toBe(1);
    expect(w.find("input[type='password']").element.disabled).toBe(true);
    await btn(w, "common.cancel").trigger("click");
    await flushPromises();
    // form stays open while disabling; completion closes it
    expect(w.text()).toContain("mfa.disableConfirmTitle");
    posts("/mfa/disable/")[0].res({ data: {} });
    await Promise.all([p1, p2]);
    await flushPromises();
    expect(w.text()).toContain("mfa.notEnabledTitle");
  });
});

// ── NotificationBell stale poll ───────────────────────────────────────
describe("Heavy56a NotificationBell stale poll", () => {
  const mountBell = () => track(mount(NotificationBell, { global: { stubs } }));

  it("poll resolving after sign-out does not resurrect the badge", async () => {
    const store = useCustomerStore();
    store.setCustomer({ id: 1, name: "A" });
    const w = mountBell();
    await flushPromises();
    expect(gets("/customer/notifications/").length).toBe(1);
    store.setCustomer(null);
    await flushPromises();
    gets("/customer/notifications/")[0].res({ data: { unread_count: 5 } });
    await flushPromises();
    expect(w.vm.unreadCount).toBe(0);
  });

  it("stale poll does not overwrite the inbox mark-read update", async () => {
    const store = useCustomerStore();
    store.setCustomer({ id: 1, name: "A" });
    const w = mountBell();
    await flushPromises();
    await w.find("button").trigger("click"); // open inbox
    await flushPromises();
    await w.find(".inbox-mark-read").trigger("click"); // emits update-unread 0
    await flushPromises();
    expect(w.vm.unreadCount).toBe(0);
    // the poll that started before mark-read lands late with the old count
    gets("/customer/notifications/")[0].res({ data: { unread_count: 7 } });
    await flushPromises();
    expect(w.vm.unreadCount).toBe(0);
  });

  it("identity switch: previous customer's slow poll cannot overwrite the new count", async () => {
    const store = useCustomerStore();
    store.setCustomer({ id: 1, name: "A" });
    const w = mountBell();
    await flushPromises();
    store.setCustomer(null);
    await flushPromises();
    store.setCustomer({ id: 2, name: "B" });
    await flushPromises();
    const polls = gets("/customer/notifications/");
    expect(polls.length).toBe(2);
    polls[1].res({ data: { unread_count: 1 } }); // B's poll lands first
    await flushPromises();
    expect(w.vm.unreadCount).toBe(1);
    polls[0].res({ data: { unread_count: 9 } }); // A's slow poll lands late
    await flushPromises();
    expect(w.vm.unreadCount).toBe(1);
  });
});

// ── StaffPinSwitch stale candidates / identity capture ────────────────
describe("Heavy56a StaffPinSwitch stale candidates", () => {
  const mountSwitch = () => track(mount(StaffPinSwitch, { global: { stubs }, attachTo: document.body }));
  const openBtn = (w) => w.find('[data-testid="pin-switch-open"]');

  it("close/reopen: slow earlier candidates fetch cannot overwrite the newer list", async () => {
    const w = mountSwitch();
    await openBtn(w).trigger("click");
    await flushPromises();
    w.vm.close();
    await flushPromises();
    await openBtn(w).trigger("click");
    await flushPromises();
    const fetches = gets("/staff/pin-switch/candidates/");
    expect(fetches.length).toBe(2);
    fetches[1].res({ data: { results: [{ id: 21, name: "Sara B" }] } });
    await flushPromises();
    expect(w.text()).toContain("Sara B");
    fetches[0].res({ data: { results: [{ id: 99, name: "Stale Old" }] } });
    await flushPromises();
    expect(w.text()).toContain("Sara B");
    expect(w.text()).not.toContain("Stale Old");
  });

  it("stale fetch finally does not clear loading while the newer fetch is in flight", async () => {
    const w = mountSwitch();
    await openBtn(w).trigger("click");
    await flushPromises();
    w.vm.close();
    await flushPromises();
    await openBtn(w).trigger("click");
    await flushPromises();
    const fetches = gets("/staff/pin-switch/candidates/");
    fetches[0].res({ data: { results: [{ id: 99, name: "Stale Old" }] } });
    await flushPromises();
    expect(w.text()).toContain("common.loading");
    expect(w.text()).not.toContain("Stale Old");
    fetches[1].res({ data: { results: [{ id: 21, name: "Sara B" }] } });
    await flushPromises();
    expect(w.text()).toContain("Sara B");
  });

  it("submit identity is captured: back/select during flight cannot rename the switch", async () => {
    const w = mountSwitch();
    await openBtn(w).trigger("click");
    await flushPromises();
    gets("/staff/pin-switch/candidates/")[0].res({
      data: { results: [{ id: 21, name: "Sara B" }, { id: 22, name: "Omar K" }] },
    });
    await flushPromises();
    w.vm.select({ id: 21, name: "Sara B" });
    w.vm.pin = "2580";
    await flushPromises();
    const p = w.vm.submit();
    await flushPromises();
    expect(posts("/staff/pin-switch/").length).toBe(1);
    expect(posts("/staff/pin-switch/")[0].body).toEqual({ staff_id: 21, pin: "2580" });
    // forced navigation while the switch POST is in flight
    w.vm.backToList();
    w.vm.select({ id: 22, name: "Omar K" });
    await flushPromises();
    expect(w.text()).toContain("Sara B");
    posts("/staff/pin-switch/")[0].res({ data: { user: { permissions: { manage_orders: true } } } });
    await p;
    await flushPromises();
    expect(toastShow).toHaveBeenCalledWith(
      expect.stringContaining('"name":"Sara B"'), "success",
    );
  });
});

// ── CustomerAuthModal Google busy lock ────────────────────────────────
describe("Heavy56a CustomerAuthModal Google lock", () => {
  const mountAuth = () => track(mount(CustomerAuthModal, { global: { stubs }, attachTo: document.body }));

  it("double Google credential callback posts once", async () => {
    const w = mountAuth();
    await flushPromises();
    const p1 = w.vm.handleGoogleCredential({ credential: "cred-1" });
    const p2 = w.vm.handleGoogleCredential({ credential: "cred-1" });
    await flushPromises();
    expect(posts("/customer/auth/google/").length).toBe(1);
    posts("/customer/auth/google/")[0].res({ data: { customer: { id: 7, name: "Lina" } } });
    await Promise.all([p1, p2]);
    await flushPromises();
    expect(w.emitted("authenticated")).toHaveLength(1);
  });

  it("close and OTP request are blocked while Google auth is in flight", async () => {
    const w = mountAuth();
    await flushPromises();
    await w.find("input[type='tel']").setValue("0612345678");
    const p = w.vm.handleGoogleCredential({ credential: "cred-1" });
    await flushPromises();
    expect(posts("/customer/auth/google/").length).toBe(1);
    // close button busy-disables and closeModal refuses
    expect(btn(w, "common.close").element.disabled).toBe(true);
    w.vm.closeModal();
    // OTP request cannot race the Google sign-in
    const pOtp = w.vm.requestOtp();
    await flushPromises();
    expect(posts("/customer/auth/phone/request/").length).toBe(0);
    expect(w.emitted("close")).toBeFalsy();
    posts("/customer/auth/google/")[0].res({ data: { customer: { id: 7, name: "Lina" } } });
    await Promise.all([p, pOtp]);
    await flushPromises();
    expect(w.emitted("authenticated")).toHaveLength(1);
  });
});
