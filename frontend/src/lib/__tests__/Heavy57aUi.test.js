// Heavy57-A UI (26 Dec 2026) — fresh areas not covered by heavy49-56-A:
// LeadCapture signup submit/pricing races, WaiterJoin forced-password
// re-entry, PushPrimingSheet dismiss/maybeShow races,
// DeliveryExceptionPanel prompt/acting/job-identity races (+ picker
// disabled while a parent action is in flight).
import { describe, expect, it, vi, beforeEach, afterEach } from "vitest";
import { mount, shallowMount, flushPromises } from "@vue/test-utils";
import { setActivePinia, createPinia } from "pinia";
import { ref, reactive } from "vue";

const getQ = [];
const postQ = [];
const defer = (q, entry) => new Promise((res, rej) => q.push({ ...entry, res, rej }));
vi.mock("../../lib/api", () => ({
  extractApiErrorMessage: (err, fallback = "") => fallback,
  default: {
    get: vi.fn((url, opts) => defer(getQ, { url, opts })),
    post: vi.fn((url, body) => defer(postQ, { url, body })),
    patch: vi.fn((url, body) => defer(postQ, { url, body })),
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
const H = vi.hoisted(() => ({
  route: null,
  router: { push: null, replace: null },
  session: { signIn: null, verifyMfa: null, error: "" },
  push: { permission: null, subscribeQ: [], checkQ: [] },
  promptQ: [],
}));
H.route = reactive({ params: {}, query: {}, path: "/signup" });
H.router.push = vi.fn(); H.router.replace = vi.fn();
H.push.permission = ref("default");
vi.mock("vue-router", () => ({
  RouterLink: { name: "RouterLink", props: ["to"], template: "<a><slot /></a>" },
  useRoute: () => H.route,
  useRouter: () => H.router,
}));
vi.mock("../../stores/session", () => ({
  useSessionStore: () => H.session,
}));
vi.mock("../../stores/tenant", () => ({
  useTenantStore: () => ({ meta: { name: "Chez Test" }, loading: false, fetchMeta: vi.fn() }),
}));
vi.mock("../../composables/useInstallPrompt", () => ({
  useInstallPrompt: () => ({ canInstall: false, isStandalone: true, install: vi.fn() }),
}));
vi.mock("../../composables/useFocusTrap", () => ({ useFocusTrap: () => {} }));
vi.mock("../../composables/useCustomerPush", () => ({
  useCustomerPush: () => ({
    supported: true,
    permission: H.push.permission,
    subscribe: () => defer(H.push.subscribeQ, {}),
    checkEnabled: () => defer(H.push.checkQ, {}),
  }),
}));
vi.mock("../../composables/usePromptModal", () => ({
  usePromptModal: () => ({ prompt: (opts) => defer(H.promptQ, { opts }) }),
}));

import LeadCapture from "../../pages/LeadCapture.vue";
import WaiterJoin from "../../pages/WaiterJoin.vue";
import PushPrimingSheet from "../../components/PushPrimingSheet.vue";
import DeliveryExceptionPanel from "../../components/DeliveryExceptionPanel.vue";

let wrappers = [];
const track = (w) => { wrappers.push(w); return w; };
const stubs = {
  Teleport: { template: "<slot />" },
  Transition: { template: "<slot />" },
  RouterLink: { template: "<a><slot /></a>" },
  AppIcon: { template: "<i />" },
};
const posts = (frag) => postQ.filter((e) => e.url.includes(frag));
const btn = (w, text) => w.findAll("button").filter((b) => b.text().trim() === text)[0];

const PLANS = [
  { code: "basic", price_monthly: "99.00", currency: "MAD", billing_period: "monthly", is_active: true },
  { code: "growth", price_monthly: "149.00", currency: "MAD", billing_period: "monthly", is_active: true },
  { code: "pro", price_monthly: "249.00", currency: "MAD", billing_period: "monthly", is_active: true },
];
let fetchQ = [];
const stubFetch = () => {
  fetchQ = [];
  vi.stubGlobal("fetch", vi.fn(() => defer(fetchQ, {})));
};
const resolveFetch = (entry, plans = PLANS) =>
  entry.res({ ok: true, json: () => Promise.resolve(plans) });

beforeEach(() => {
  getQ.length = 0; postQ.length = 0;
  H.push.subscribeQ.length = 0; H.push.checkQ.length = 0; H.promptQ.length = 0;
  H.push.permission.value = "default";
  H.route.query = {}; H.route.params = {};
  H.router.push = vi.fn(); H.router.replace = vi.fn();
  H.session.error = "";
  document.body.innerHTML = "";
  localStorage.clear();
  setActivePinia(createPinia());
  vi.clearAllMocks();
});
afterEach(() => {
  wrappers.forEach((w) => w.unmount()); wrappers = [];
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

// ── LeadCapture ───────────────────────────────────────────────────────
describe("Heavy57a LeadCapture signup races", () => {
  const mountLead = async () => {
    stubFetch();
    const w = track(shallowMount(LeadCapture, { global: { stubs } }));
    resolveFetch(fetchQ[0]);
    await flushPromises();
    const inputs = w.findAll("input");
    await inputs[0].setValue("Chez Test");
    await inputs[2].setValue("owner@example.com");
    await inputs[3].setValue("+212612345678");
    await inputs[4].setValue("password-1");
    return w;
  };

  it("second submit while in flight does not re-validate over the first", async () => {
    const w = await mountLead();
    const p1 = w.vm.submit();
    await flushPromises();
    expect(posts("/public/signup/").length).toBe(1);
    // User (or autofill) clears a field mid-flight, Enter-repeat fires:
    // pre-fix validate() ran before the submitting guard and painted a
    // fresh field error over the in-flight signup.
    w.vm.form.email = "";
    const p2 = w.vm.submit();
    await flushPromises();
    expect(posts("/public/signup/").length).toBe(1);
    expect(w.vm.errors.email).toBe("");
    posts("/public/signup/")[0].res({
      data: { tenant: { name: "Chez Test", slug: "chez-test" }, trial_days: 14 },
    });
    await Promise.all([p1, p2]);
    await flushPromises();
    expect(w.text()).toContain("signup.successTitle");
  });

  it("form fields, plan cards and business-type select busy-disable while submitting", async () => {
    const w = await mountLead();
    const p = w.vm.submit();
    await flushPromises();
    // (the honeypot input stays enabled — it is not a user field)
    for (const input of w.findAll("input").filter((i) => !i.classes().includes("hidden"))) {
      expect(input.element.disabled).toBe(true);
    }
    expect(w.find("select").element.disabled).toBe(true);
    for (const card of w.findAll(".ui-selection-card")) {
      expect(card.element.disabled).toBe(true);
    }
    posts("/public/signup/")[0].res({
      data: { tenant: { name: "Chez Test", slug: "chez-test" }, trial_days: 14 },
    });
    await p;
  });

  it("route-query change during submit does not flip plan/type under the payload", async () => {
    const w = await mountLead();
    const p = w.vm.submit();
    await flushPromises();
    expect(posts("/public/signup/")[0].body.plan_code).toBe("basic");
    H.route.query = { plan: "pro", type: "retail" };
    await flushPromises();
    expect(w.vm.form.plan_code).toBe("basic");
    expect(w.vm.form.business_type).toBe("restaurant");
    posts("/public/signup/")[0].res({
      data: { tenant: { name: "Chez Test", slug: "chez-test" }, trial_days: 14 },
    });
    await p;
  });

  it("stale pricing load cannot overwrite a newer one (retry race)", async () => {
    stubFetch();
    const w = track(shallowMount(LeadCapture, { global: { stubs } }));
    // onMounted load is fetchQ[0]; a retry starts fetchQ[1].
    const retry = w.vm.loadPricing();
    expect(fetchQ.length).toBe(2);
    // Newer load resolves first: growth paused.
    const newer = PLANS.map((r) => (r.code === "growth" ? { ...r, is_active: false } : r));
    resolveFetch(fetchQ[1], newer);
    await flushPromises();
    // Stale first load resolves late with everything sellable.
    resolveFetch(fetchQ[0], PLANS);
    await retry;
    await flushPromises();
    const cards = w.findAll(".ui-selection-card");
    expect(cards[1].element.disabled).toBe(true);
  });

  it("pricing landing during submit does not reselect the plan", async () => {
    stubFetch();
    const w = track(shallowMount(LeadCapture, { global: { stubs } }));
    resolveFetch(fetchQ[0]);
    await flushPromises();
    const inputs = w.findAll("input");
    await inputs[0].setValue("Chez Test");
    await inputs[2].setValue("owner@example.com");
    await inputs[3].setValue("+212612345678");
    await inputs[4].setValue("password-1");
    // Pick growth, start a pricing reload, then submit.
    await w.findAll(".ui-selection-card")[1].trigger("click");
    expect(w.vm.form.plan_code).toBe("growth");
    const reload = w.vm.loadPricing();
    const p = w.vm.submit();
    await flushPromises();
    expect(posts("/public/signup/")[0].body.plan_code).toBe("growth");
    // Reload lands mid-flight saying growth is now paused: the form
    // must not silently reselect basic under the submitted payload.
    const paused = PLANS.map((r) => (r.code === "growth" ? { ...r, is_active: false } : r));
    resolveFetch(fetchQ[1], paused);
    await reload;
    await flushPromises();
    expect(w.vm.form.plan_code).toBe("growth");
    posts("/public/signup/")[0].res({
      data: { tenant: { name: "Chez Test", slug: "chez-test" }, trial_days: 14 },
    });
    await p;
  });
});

// ── WaiterJoin forced password change ─────────────────────────────────
describe("Heavy57a WaiterJoin forced-password re-entry", () => {
  const mountForce = async () => {
    H.session.signIn = vi.fn(() =>
      Promise.resolve({ must_change_password: true }));
    const w = track(shallowMount(WaiterJoin, { global: { stubs } }));
    await flushPromises();
    const inputs = w.findAll("input");
    await inputs[0].setValue("staff@example.com");
    await inputs[1].setValue("temp-pass-1");
    await w.vm.submit();
    await flushPromises();
    const pw = w.findAll("input");
    await pw[0].setValue("temp-pass-1");
    await pw[1].setValue("new-pass-123");
    await pw[2].setValue("new-pass-123");
    return w;
  };

  it("Enter-repeat forced-password submit posts once only", async () => {
    const w = await mountForce();
    const p1 = w.vm.submitForcePasswordChange();
    const p2 = w.vm.submitForcePasswordChange();
    await flushPromises();
    expect(posts("/staff/change-password/").length).toBe(1);
    posts("/staff/change-password/")[0].res({ data: {} });
    await Promise.all([p1, p2]);
    await flushPromises();
    expect(H.router.replace).toHaveBeenCalledTimes(1);
  });

  it("second submit after success does not post again", async () => {
    const w = await mountForce();
    const p = w.vm.submitForcePasswordChange();
    await flushPromises();
    posts("/staff/change-password/")[0].res({ data: {} });
    await p;
    await flushPromises();
    await w.vm.submitForcePasswordChange();
    await flushPromises();
    expect(posts("/staff/change-password/").length).toBe(1);
  });
});

// ── PushPrimingSheet ──────────────────────────────────────────────────
describe("Heavy57a PushPrimingSheet races", () => {
  const mountPush = async () => {
    const w = track(mount(PushPrimingSheet, { global: { stubs } }));
    const showing = w.vm.maybeShow();
    await flushPromises();
    H.push.checkQ[0].res(true);
    await showing;
    await flushPromises();
    expect(w.text()).toContain("pushPrime.title");
    return w;
  };

  it("backdrop/Escape dismiss is refused while accept is in flight", async () => {
    const w = await mountPush();
    await btn(w, "pushPrime.allow").trigger("click");
    await flushPromises();
    expect(H.push.subscribeQ.length).toBe(1);
    // Backdrop click (click.self on the overlay) during subscribe:
    const overlay = w.find(".fixed");
    await overlay.trigger("click");
    await flushPromises();
    expect(w.text()).toContain("pushPrime.title");
    expect(localStorage.getItem("push_prime_dismissed_at")).toBeNull();
    H.push.subscribeQ[0].res();
    await flushPromises();
    expect(w.text()).not.toContain("pushPrime.title");
  });

  it("concurrent maybeShow calls check/show once only", async () => {
    const w = track(mount(PushPrimingSheet, { global: { stubs } }));
    const a = w.vm.maybeShow();
    const b = w.vm.maybeShow();
    await flushPromises();
    expect(H.push.checkQ.length).toBe(1);
    H.push.checkQ[0].res(true);
    await Promise.all([a, b]);
    await flushPromises();
    expect(w.text()).toContain("pushPrime.title");
  });

  it("maybeShow landing after a dismissal was recorded does not show", async () => {
    const w = track(mount(PushPrimingSheet, { global: { stubs } }));
    const showing = w.vm.maybeShow();
    await flushPromises();
    // Another tab/surface recorded the dismissal while checkEnabled flew.
    localStorage.setItem("push_prime_dismissed_at", String(Date.now()));
    H.push.checkQ[0].res(true);
    await showing;
    await flushPromises();
    expect(w.text()).not.toContain("pushPrime.title");
  });
});

// ── DeliveryExceptionPanel ────────────────────────────────────────────
describe("Heavy57a DeliveryExceptionPanel races", () => {
  const fmtMoney = (n) => `${n} MAD`;
  const mountPanel = (props) =>
    track(mount(DeliveryExceptionPanel, {
      props: { fmtMoney, mode: "owner", orderId: 7, ...props },
      global: { stubs },
    }));

  it("fail-frozen prompt resolving after acting started emits nothing", async () => {
    const w = mountPanel({ job: { id: 11, status: "frozen" }, acting: false });
    await btn(w, "dailyReady.frozenFail").trigger("click");
    await flushPromises();
    expect(H.promptQ.length).toBe(1);
    await w.setProps({ acting: true });
    H.promptQ[0].res("driver unreachable");
    await flushPromises();
    expect(w.emitted("action")).toBeUndefined();
  });

  it("fail-frozen prompt resolving after the job switched emits nothing", async () => {
    const w = mountPanel({ job: { id: 11, status: "frozen" }, acting: false });
    await btn(w, "dailyReady.frozenFail").trigger("click");
    await flushPromises();
    await w.setProps({ job: { id: 12, status: "frozen" }, orderId: 8 });
    H.promptQ[0].res("driver unreachable");
    await flushPromises();
    expect(w.emitted("action")).toBeUndefined();
  });

  it("double fail-frozen click opens one prompt only", async () => {
    const w = mountPanel({ job: { id: 11, status: "frozen" }, acting: false });
    const b = btn(w, "dailyReady.frozenFail");
    const p1 = b.trigger("click");
    const p2 = b.trigger("click");
    await Promise.all([p1, p2]);
    await flushPromises();
    expect(H.promptQ.length).toBe(1);
    H.promptQ[0].res(null);
    await flushPromises();
    expect(w.emitted("action")).toBeUndefined();
  });

  it("confirm-return click while acting emits nothing (handler guard)", async () => {
    const w = mountPanel({ job: { id: 11, status: "returned" }, acting: true });
    // Call the handler directly: a queued double-tap can land after
    // acting flips, past the disabled attribute.
    w.vm.confirmReturn("refund_cancel");
    await flushPromises();
    expect(w.emitted("action")).toBeUndefined();
  });

  it("reassign picker is disabled while a parent action is in flight", async () => {
    const w = mountPanel({ job: { id: 11, status: "frozen" }, acting: true });
    const pickerBtn = btn(w, "driverAssign.assignCta") || btn(w, "driverAssign.reassignCta");
    expect(pickerBtn.element.disabled).toBe(true);
  });
});
