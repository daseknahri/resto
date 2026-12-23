/** Newwork23 B onboarding/commercial proof (23 Dec 2026).
 * - LeadCapture: pricing fetch failure was a silent dead-end (all cards
 *   disabled, no reason/retry); success hid trial end + first amount.
 * - OwnerBilling: /owner/billing/ failure silently removed the cash
 *   pay section (targets/requests already had error+retry).
 * - Activate: hostile `next` was pushed unsanitized (SignIn sanitizes).
 * - OwnerHelp: "use the contact page" with no link and no support
 *   WhatsApp CTA.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { shallowMount, flushPromises } from "@vue/test-utils";
import { setActivePinia, createPinia } from "pinia";

vi.mock("../../composables/useI18n", () => ({
  useI18n: () => ({
    t: (k, p) => (p ? `${k}(${JSON.stringify(p)})` : k),
    formatDateTime: (v) => String(v),
    currentLocale: { value: "en" },
  }),
}));

const apiState = vi.hoisted(() => ({ routes: {}, postData: {} }));
vi.mock("../../lib/api", () => ({
  extractApiErrorMessage: (err, fallback = "") => fallback,
  default: {
    get: vi.fn((url) => {
      const hit = Object.keys(apiState.routes).find((f) => url.includes(f));
      const v = hit ? apiState.routes[hit] : { data: {} };
      return v instanceof Error ? Promise.reject(v) : Promise.resolve(v);
    }),
    post: vi.fn(() => Promise.resolve({ data: apiState.postData })),
    patch: vi.fn(() => Promise.resolve({ data: {} })),
    delete: vi.fn(() => Promise.resolve({ data: {} })),
  },
}));

const { routeState, routerSpies } = vi.hoisted(() => ({
  routeState: { params: {}, query: {}, path: "/signup" },
  routerSpies: { push: null, replace: null },
}));
vi.mock("vue-router", () => ({
  useRoute: () => routeState,
  useRouter: () => routerSpies,
  RouterLink: {
    name: "RouterLink",
    props: ["to"],
    template: '<a :data-to="JSON.stringify(to)"><slot /></a>',
  },
}));

import LeadCapture from "../LeadCapture.vue";
import OwnerBilling from "../OwnerBilling.vue";
import Activate from "../Activate.vue";
import OwnerHelp from "../OwnerHelp.vue";
import { useTenantStore } from "../../stores/tenant";
import { useActivationStore } from "../../stores/activation";

const RouterLinkStub = {
  props: ["to"],
  template: '<a :data-to="JSON.stringify(to)"><slot /></a>',
};

describe("newwork23-b onboarding/commercial", () => {
  beforeEach(() => {
    localStorage.clear();
    sessionStorage.clear();
    setActivePinia(createPinia());
    routeState.query = {};
    routeState.params = {};
    apiState.routes = {};
    apiState.postData = {};
    routerSpies.push = vi.fn();
    routerSpies.replace = vi.fn(() => Promise.resolve());
    vi.clearAllMocks();
  });
  afterEach(() => vi.unstubAllGlobals());

  it("LeadCapture pricing failure shows a reason + retry, not a dead form", async () => {
    vi.stubGlobal("fetch", vi.fn(() => Promise.reject(new Error("down"))));
    const wrapper = shallowMount(LeadCapture);
    await flushPromises();
    expect(wrapper.text()).toContain("signup.pricingUnavailable");
    expect(wrapper.find('[data-testid="pricing-retry"]').exists()).toBe(true);
  });

  it("LeadCapture success shows trial end and first amount due", async () => {
    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve({
      ok: true,
      json: () => Promise.resolve([
        { code: "basic", price_monthly: "99.00", currency: "MAD", billing_period: "monthly", is_active: true, trial_days: 14, grace_days: 7 },
      ]),
    })));
    apiState.postData = {
      tenant: { name: "Chez Test", slug: "chez-test", domain: "chez-test.kepoli.app" },
      trial_days: 14,
      billing: {
        in_trial: true, trial_ends_at: "2027-01-06T10:00:00+00:00",
        amount_due: "99.00", currency: "MAD",
        current_invoice: { amount: "99.00", currency: "MAD", due_date: "2027-01-06" },
      },
    };
    const wrapper = shallowMount(LeadCapture);
    await flushPromises();
    // Trial note is parameterised from live pricing, not hardcoded copy.
    expect(wrapper.text()).toContain('signup.trialNote({"days":14,"grace":7})');
    const inputs = wrapper.findAll("input");
    await inputs[0].setValue("Chez Test");
    await inputs[2].setValue("owner@example.com");
    await inputs[3].setValue("0612345678");
    await inputs[4].setValue("password123");
    await wrapper.find("form").trigger("submit");
    await flushPromises();
    expect(wrapper.text()).toContain("signup.successTitle");
    expect(wrapper.text()).toContain("2027-01-06");
    expect(wrapper.text()).toContain("99.00");
  });

  it("OwnerBilling cash-section failure shows error + retry", async () => {
    apiState.routes = { "owner/billing": new Error("down") };
    const wrapper = shallowMount(OwnerBilling, {
      global: { stubs: { Transition: { template: "<slot />" } } },
    });
    await flushPromises();
    expect(wrapper.find("#billing-cash-error").exists()).toBe(true);
    expect(wrapper.text()).toContain("cashBilling.loadFailed");
  });

  it("Activate sanitizes a hostile next before navigating", async () => {
    routeState.query = { token: "seed-token", next: "//evil.com/phish" };
    useActivationStore().$patch({ success: false });
    const store = useActivationStore();
    store.activate = vi.fn(async () => { store.success = true; });
    const wrapper = shallowMount(Activate, {
      global: { stubs: { RouterLink: RouterLinkStub } },
    });
    await flushPromises();
    const inputs = wrapper.findAll("input");
    await inputs[1].setValue("password123");
    await inputs[2].setValue("password123");
    await wrapper.find("form").trigger("submit");
    await flushPromises();
    expect(routerSpies.push).toHaveBeenCalledWith("/owner/onboarding");
    expect(routerSpies.push).not.toHaveBeenCalledWith("//evil.com/phish");
  });

  it("OwnerHelp links contact + billing and shows support WhatsApp when configured", async () => {
    useTenantStore().meta = {
      profile: { menu_only_mode: true },
      billing: { support_whatsapp_url: "https://wa.me/212600000099" },
    };
    const wrapper = shallowMount(OwnerHelp, {
      global: { stubs: { AppIcon: true, RouterLink: RouterLinkStub } },
    });
    await flushPromises();
    const html = wrapper.html();
    expect(html).toContain("contact");
    expect(html).toContain("owner-profile");
    expect(html).toContain("https://wa.me/212600000099");
    expect(wrapper.text()).toContain("ownerHelp.supportWhatsappCta");
  });
});
