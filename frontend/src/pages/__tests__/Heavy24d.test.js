/** Heavy24 D onboarding/commercial proof (23 Dec 2026).
 * - Home/Blog hardcoded "14 days" trial (TRIAL_DAYS env-configurable;
 *   signup already parameterised in newwork23 B, landing/blog were not)
 *   and EN journey text priced only 99/249, omitting the 149 tier.
 * - Signup coded errors (email_exists/plan_unavailable/...) showed raw
 *   English BE detail; owner_name/plan_code field errors had no slot.
 * - OwnerHome invited sharing the menu link before first order even
 *   when the menu was never published (dead link for the first client).
 */
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { shallowMount, flushPromises } from "@vue/test-utils";
import { setActivePinia, createPinia } from "pinia";

vi.mock("../../composables/useI18n", () => ({
  useI18n: () => ({
    t: (k, p) => (p ? `${k}(${JSON.stringify(p)})` : k),
    formatNumber: (v) => String(v),
    formatDateTime: (v) => String(v),
    currentLocale: { value: "en" },
  }),
}));

const apiState = vi.hoisted(() => ({ routes: {}, postImpl: null }));
vi.mock("../../lib/api", () => ({
  extractApiErrorMessage: (err, fallback = "") => fallback,
  default: {
    get: vi.fn((url) => {
      const hit = Object.keys(apiState.routes).find((f) => url.includes(f));
      return Promise.resolve(hit ? apiState.routes[hit] : { data: {} });
    }),
    post: vi.fn((...args) =>
      apiState.postImpl
        ? apiState.postImpl(...args)
        : Promise.resolve({ data: {} })),
    patch: vi.fn(() => Promise.resolve({ data: {} })),
    delete: vi.fn(() => Promise.resolve({ data: {} })),
  },
}));

const RouterLinkStub = vi.hoisted(() => ({
  name: "RouterLink",
  props: ["to"],
  template: '<a :data-to="JSON.stringify(to)"><slot /></a>',
}));
const routeState = vi.hoisted(() => ({ params: {}, query: {} }));
vi.mock("vue-router", () => ({
  RouterLink: RouterLinkStub,
  useRoute: () => routeState,
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(() => Promise.resolve()) }),
}));

import Home from "../Home.vue";
import BlogIndex from "../BlogIndex.vue";
import LeadCapture from "../LeadCapture.vue";
import OwnerHome from "../OwnerHome.vue";

const pricingFetch = (trialDays, rows) =>
  vi.fn(() =>
    Promise.resolve({
      ok: true,
      json: () =>
        Promise.resolve(
          rows || [
            {
              code: "basic", price_monthly: "99.00", currency: "MAD",
              billing_period: "monthly", is_active: true,
              trial_days: trialDays, grace_days: 7,
            },
            {
              code: "growth", price_monthly: "149.00", currency: "MAD",
              billing_period: "monthly", is_active: true,
              trial_days: trialDays, grace_days: 7,
            },
            {
              code: "pro", price_monthly: "249.00", currency: "MAD",
              billing_period: "monthly", is_active: true,
              trial_days: trialDays, grace_days: 7,
            },
          ],
        ),
    }),
  );

const fillSignup = async (wrapper) => {
  const inputs = wrapper.findAll("input");
  await inputs[0].setValue("Chez Test");
  await inputs[2].setValue("owner@example.com");
  await inputs[3].setValue("0612345678");
  await inputs[4].setValue("password123");
};

describe("heavy24-d onboarding/commercial", () => {
  let wrapper;
  beforeEach(() => {
    localStorage.clear();
    sessionStorage.clear();
    setActivePinia(createPinia());
    routeState.query = {};
    routeState.params = {};
    apiState.routes = {};
    apiState.postImpl = null;
    vi.clearAllMocks();
  });
  afterEach(() => {
    if (wrapper) wrapper.unmount();
    wrapper = undefined;
    vi.unstubAllGlobals();
  });

  it("Home journey trial copy uses live trial_days, not hardcoded 14", async () => {
    vi.stubGlobal("fetch", pricingFetch(21));
    wrapper = shallowMount(Home, {
      global: { stubs: { RouterLink: RouterLinkStub, Transition: { template: "<slot />" } } },
    });
    await flushPromises();
    expect(wrapper.text()).toContain('home.journeyStep2Title({"days":21})');
    expect(wrapper.text()).toContain('home.journeyCta({"days":21})');
  });

  it("Blog CTA trial copy uses live trial_days, not hardcoded 14", async () => {
    vi.stubGlobal("fetch", pricingFetch(21));
    wrapper = shallowMount(BlogIndex, {
      global: { stubs: { RouterLink: RouterLinkStub } },
    });
    await flushPromises();
    expect(wrapper.text()).toContain('blog.ctaBody({"days":21})');
    expect(wrapper.text()).toContain('blog.ctaSignup({"days":21})');
  });

  it("Signup email_exists maps to a localized field error, not raw English", async () => {
    vi.stubGlobal("fetch", pricingFetch(14));
    apiState.postImpl = () =>
      Promise.reject({
        response: {
          data: {
            code: "email_exists",
            detail: "This email already has an account. Sign in instead.",
          },
        },
      });
    wrapper = shallowMount(LeadCapture);
    await flushPromises();
    await fillSignup(wrapper);
    await wrapper.find("form").trigger("submit");
    await flushPromises();
    expect(wrapper.text()).toContain("signup.emailExists");
    expect(wrapper.text()).not.toContain("This email already has an account");
  });

  it("Signup owner_name/plan_code field errors are visible", async () => {
    vi.stubGlobal("fetch", pricingFetch(14));
    apiState.postImpl = () =>
      Promise.reject({
        response: {
          data: {
            errors: {
              owner_name: "Owner name is too long.",
              plan_code: "Choose a plan.",
            },
          },
        },
      });
    wrapper = shallowMount(LeadCapture);
    await flushPromises();
    await fillSignup(wrapper);
    await wrapper.find("form").trigger("submit");
    await flushPromises();
    expect(wrapper.text()).toContain("Owner name is too long.");
    expect(wrapper.text()).toContain("Choose a plan.");
  });

  it("Signup plan_unavailable refreshes pricing instead of retrying a dead tier", async () => {
    const fetchMock = pricingFetch(14);
    vi.stubGlobal("fetch", fetchMock);
    apiState.postImpl = () =>
      Promise.reject({
        response: {
          data: {
            code: "plan_unavailable",
            detail: "This plan is not available yet. Choose another plan.",
          },
        },
      });
    wrapper = shallowMount(LeadCapture);
    await flushPromises();
    const before = fetchMock.mock.calls.length;
    await fillSignup(wrapper);
    await wrapper.find("form").trigger("submit");
    await flushPromises();
    expect(wrapper.text()).toContain("signup.planUnavailable");
    expect(fetchMock.mock.calls.length).toBeGreaterThan(before);
  });

  it("OwnerHome does not invite sharing an unpublished menu before first order", async () => {
    apiState.routes = {
      "/meta/": { data: { profile: { is_menu_published: false, is_open: true } } },
    };
    wrapper = shallowMount(OwnerHome, {
      global: {
        stubs: {
          RouterLink: RouterLinkStub,
          Transition: { template: "<slot />" },
          Teleport: { template: "<slot />" },
        },
      },
    });
    await flushPromises();
    await flushPromises();
    expect(wrapper.text()).toContain("ownerHome.noOrdersYet");
    expect(wrapper.text()).not.toContain("ownerHome.noOrdersShareHint");
  });
});
