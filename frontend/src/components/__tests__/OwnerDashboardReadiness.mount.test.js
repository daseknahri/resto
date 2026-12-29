/**
 * Mount test for OwnerDashboardReadiness.vue — G4b-E (B-38).
 *
 * WHY: the categories/dishes fetch failure used to emit "loaded" with all-zero
 * counts, so a network failure made an established restaurant look unlaunched
 * (0%, every item "missing") — and drafts counted as "added". Mounting the REAL
 * component exercises the fetch → counts → emit path end to end.
 *
 * Pattern-faithful to components/__tests__/OwnerDashboardDishPanel.mount.test.js:
 *   - mount + real pinia (tenant store runs for real; the profile is empty in
 *     these tests, so contact/theme/published checks are all false) + mocked
 *     lib/api, URL-routed per test via mockImplementation
 *   - useI18n mocked (key verbatim → assertions read the raw key)
 *   - vue-router mocked with a RouterLink stub (the component imports RouterLink
 *     and renders it for each not-ready checklist item).
 */
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { mount, flushPromises } from "@vue/test-utils";
import { setActivePinia, createPinia } from "pinia";

vi.mock("../../composables/useI18n", () => ({
  useI18n: () => ({
    t: (k, p) => (p ? `${k}(${JSON.stringify(p)})` : k),
  }),
}));

const RouterLinkStub = vi.hoisted(() => ({ name: "RouterLink", props: ["to"], template: "<a><slot /></a>" }));
vi.mock("vue-router", () => ({
  RouterLink: RouterLinkStub,
}));

vi.mock("../../lib/api", () => ({
  default: {
    get: vi.fn(() => Promise.resolve({ data: [] })),
    post: vi.fn(() => Promise.resolve({ data: {} })),
    patch: vi.fn(() => Promise.resolve({ data: {} })),
    delete: vi.fn(() => Promise.resolve({ data: {} })),
  },
}));

import api from "../../lib/api";
import OwnerDashboardReadiness from "../OwnerDashboardReadiness.vue";
import { useTenantStore } from "../../stores/tenant";

const mountReadiness = () =>
  mount(OwnerDashboardReadiness, {
    global: {
      stubs: {
        RouterLink: RouterLinkStub,
      },
    },
  });

const retryButton = (wrapper) =>
  wrapper.findAll("button").find((b) => b.text().includes("common.retry"));

describe("OwnerDashboardReadiness — G4b-E (B-38 error state + published counts)", () => {
  let wrapper;

  beforeEach(() => {
    localStorage.clear();
    setActivePinia(createPinia());
    vi.clearAllMocks();
    api.get.mockImplementation(() => Promise.resolve({ data: [] }));
  });

  afterEach(() => {
    if (wrapper) wrapper.unmount();
    wrapper = undefined;
  });

  // B-38 (published counts): 1 published + 1 draft category, 2 published +
  // 1 draft dish → the emitted counts are 1 / 2, not 2 / 3. With the empty
  // tenant profile only the amin product step ticks, so the score is
  // 1 of 7 = 14% with 6 steps left (publish step added 29 Dec).
  it("counts published items only — drafts do not score as added", async () => {
    api.get.mockImplementation((url) =>
      url.includes("/super-categories/")
        ? Promise.resolve({ data: [{ id: 1, is_published: true }] })
        : url.includes("/categories/")
          ? Promise.resolve({ data: [
              { id: 1, super_category: 1, slug: "starters", name: "Starters", is_published: true },
              { id: 2, super_category: 1, slug: "secret", name: "Secret", is_published: false },
            ] })
          : url.includes("/dishes/")
            ? Promise.resolve({ data: [
                { category: 1, slug: "soup", name: "Soup", is_published: true, is_available: true },
                { category: 1, slug: "salad", name: "Salad", is_published: true, is_available: true },
                { category: 1, slug: "draft", name: "Draft", is_published: false, is_available: true },
              ] })
            : Promise.resolve({ data: [] }),
    );

    wrapper = mountReadiness();
    await flushPromises();
    await flushPromises();

    expect(wrapper.exists()).toBe(true);
    const loaded = wrapper.emitted("loaded");
    expect(loaded).toBeTruthy();
    expect(loaded[0][0].categoriesCount).toBe(1);
    expect(loaded[0][0].dishesCount).toBe(2);
    expect(wrapper.emitted("error")).toBeFalsy();
    expect(wrapper.text()).toContain("14%");
    expect(wrapper.text()).toContain('ownerHome.setupStepsLeft_other({"count":6})');
    expect(wrapper.text()).toContain("ownerHome.setupStepProduct");
  });

  // B-38 (error state): fetch failure → NO "loaded" with zeros, an "error"
  // emit instead, and an error + Retry UI (not a false 0% checklist).
  it("emits error (not zero counts) and shows Retry when the fetch fails", async () => {
    api.get.mockImplementation(() => Promise.reject(new Error("network down")));

    wrapper = mountReadiness();
    await flushPromises();
    await flushPromises();

    expect(wrapper.exists()).toBe(true);
    expect(wrapper.emitted("loaded")).toBeFalsy();
    expect(wrapper.emitted("error")).toBeTruthy();
    expect(wrapper.text()).toContain("ownerHome.readinessLoadError");
    expect(wrapper.text()).not.toContain("0%");
    expect(retryButton(wrapper)).not.toBeUndefined();

    // Retry with the network healthy again → the checklist loads.
    api.get.mockImplementation((url) =>
      url.includes("/super-categories/")
        ? Promise.resolve({ data: [{ id: 1, is_published: true }] })
        : url.includes("/categories/")
          ? Promise.resolve({ data: [{ id: 1, super_category: 1, slug: "starters", name: "Starters", is_published: true }] })
          : url.includes("/dishes/")
            ? Promise.resolve({ data: [{ category: 1, slug: "soup", name: "Soup", is_published: true, is_available: true }] })
            : Promise.resolve({ data: [] }),
    );
    await retryButton(wrapper).trigger("click");
    await flushPromises();
    await flushPromises();

    expect(wrapper.emitted("loaded")).toBeTruthy();
    expect(wrapper.emitted("loaded")[0][0].categoriesCount).toBe(1);
    expect(wrapper.text()).not.toContain("ownerHome.readinessLoadError");
    expect(wrapper.text()).toContain("14%");
  });

  // Draft-only menu → counts are 0 / 0 and the score is genuinely 0% (this is
  // a real empty menu, not a fetch failure — no error UI).
  it("scores a drafts-only menu at 0% without an error state", async () => {
    api.get.mockImplementation((url) =>
      url.includes("/categories/")
        ? Promise.resolve({ data: [{ slug: "secret", name: "Secret", is_published: false }] })
        : url.includes("/dishes/")
          ? Promise.resolve({ data: [{ slug: "draft", name: "Draft", is_published: false, is_available: true }] })
          : Promise.resolve({ data: [] }),
    );

    wrapper = mountReadiness();
    await flushPromises();
    await flushPromises();

    expect(wrapper.exists()).toBe(true);
    const loaded = wrapper.emitted("loaded");
    expect(loaded).toBeTruthy();
    expect(loaded[0][0].categoriesCount).toBe(0);
    expect(loaded[0][0].dishesCount).toBe(0);
    expect(wrapper.emitted("error")).toBeFalsy();
    expect(wrapper.text()).toContain("0%");
    expect(wrapper.text()).not.toContain("ownerHome.readinessLoadError");
  });
});

describe("OwnerDashboardReadiness — amin 7-step fitting", () => {
  let wrapper;

  beforeEach(() => {
    localStorage.clear();
    setActivePinia(createPinia());
    vi.clearAllMocks();
    api.get.mockImplementation(() => Promise.resolve({ data: [] }));
  });

  afterEach(() => {
    if (wrapper) wrapper.unmount();
    wrapper = undefined;
  });

  const menuRoutes = (extra = {}) => (url) =>
    url.includes("/super-categories/")
      ? Promise.resolve({ data: [{ id: 1, is_published: true }] })
      : url.includes("/categories/")
        ? Promise.resolve({ data: [{ id: 1, super_category: 1, slug: "starters", name: "Starters", is_published: true }] })
        : url.includes("/dishes/")
          ? Promise.resolve({ data: [{ category: 1, slug: "soup", name: "Soup", is_published: true, is_available: true }] })
          : extra[Object.keys(extra).find((frag) => url.includes(frag))] ||
            Promise.resolve({ data: [] });

  // Demo rows are seeded sample content: a demo-only menu must not tick
  // the product step, while the emitted counts stay untouched.
  it("demo-only dishes do not tick the product step (emit unchanged)", async () => {
    api.get.mockImplementation((url) =>
      url.includes("/super-categories/")
        ? Promise.resolve({ data: [{ id: 1, is_published: true }] })
        : url.includes("/categories/")
          ? Promise.resolve({ data: [{ id: 1, super_category: 1, slug: "starters", name: "Starters", is_published: true }] })
          : url.includes("/dishes/")
            ? Promise.resolve({ data: [{ category: 1, slug: "demo", name: "Demo", is_published: true, is_available: true, is_demo: true }] })
            : Promise.resolve({ data: [] }),
    );

    wrapper = mountReadiness();
    await flushPromises();
    await flushPromises();

    expect(wrapper.emitted("loaded")[0][0].dishesCount).toBe(1);
    expect(wrapper.text()).toContain("0%");
    expect(wrapper.text()).toContain('ownerHome.setupStepsLeft_other({"count":7})');
  });

  // Core complete (published + product + WhatsApp + first order) hides the
  // card even with polish steps missing — established tenants not nagged.
  // P1 first order comes from the analytics summary (orders started ever;
  // the 30d count remains a fallback signal).
  it("menu-only core-complete hides the card; first order from analytics", async () => {
    useTenantStore().$patch({
      meta: {
        profile: {
          menu_only_mode: true,
          is_menu_published: true,
          whatsapp: "0612345678",
        },
      },
    });
    api.get.mockImplementation(
      menuRoutes({
        "/analytics/summary/": Promise.resolve({
          data: { days: 30, counts: { order_handoff_click: 3 } },
        }),
      })
    );

    wrapper = mountReadiness();
    await flushPromises();
    await flushPromises();

    expect(wrapper.emitted("loaded")).toBeTruthy();
    expect(wrapper.text()).not.toContain("ownerHome.setupStepProduct");
    expect(wrapper.text()).not.toContain("ownerHome.launchChecklist");
    const analyticsCalls = api.get.mock.calls.filter(([url]) =>
      String(url).includes("/analytics/summary/")
    );
    expect(analyticsCalls).toHaveLength(1);
  });

  // P1 with no orders started yet: card shows, first-order step unticked.
  it("menu-only without orders started keeps the card visible", async () => {
    useTenantStore().$patch({
      meta: {
        profile: {
          menu_only_mode: true,
          is_menu_published: true,
          whatsapp: "0612345678",
        },
      },
    });
    api.get.mockImplementation(
      menuRoutes({
        "/analytics/summary/": Promise.resolve({
          data: { days: 30, counts: { order_handoff_click: 0 } },
        }),
      })
    );

    wrapper = mountReadiness();
    await flushPromises();
    await flushPromises();

    expect(wrapper.text()).toContain("ownerHome.setupStepFirstOrder");
    // product + whatsapp + publish done = 3 of 7.
    expect(wrapper.text()).toContain("43%");
  });
});

describe("OwnerDashboardReadiness — deterministic next step (no duplicate banner)", () => {
  let wrapper;

  beforeEach(() => {
    localStorage.clear();
    setActivePinia(createPinia());
    vi.clearAllMocks();
    api.get.mockImplementation(() => Promise.resolve({ data: [] }));
  });

  afterEach(() => {
    if (wrapper) wrapper.unmount();
    wrapper = undefined;
  });

  const routes = (extra = {}) => (url) =>
    url.includes("/super-categories/")
      ? Promise.resolve({ data: [{ id: 1, is_published: true }] })
      : url.includes("/categories/")
        ? Promise.resolve({ data: [{ id: 1, super_category: 1, slug: "starters", name: "Starters", is_published: true }] })
        : url.includes("/dishes/")
          ? Promise.resolve({ data: [{ category: 1, slug: "soup", name: "Soup", is_published: true, is_available: true }] })
          : extra[Object.keys(extra).find((frag) => url.includes(frag))] ||
            Promise.resolve({ data: [] });

  // Product done, everything else missing → exactly ONE card is the next
  // step (logo, first incomplete in amin order), marked + deep-linked,
  // loaded emit preserved. No second banner repeating steps-left/action.
  it("marks exactly one next-step card with its deep link", async () => {
    api.get.mockImplementation(routes());

    wrapper = mountReadiness();
    await flushPromises();
    await flushPromises();

    expect(wrapper.emitted("loaded")).toBeTruthy();
    const nextCards = wrapper.findAll('[data-next-step="true"]');
    expect(nextCards).toHaveLength(1);
    expect(nextCards[0].attributes("aria-current")).toBe("step");
    expect(nextCards[0].text()).toContain("ownerHome.setupNextStep");
    expect(nextCards[0].text()).toContain("ownerHome.setupStepLogo");
    const links = nextCards[0].findAllComponents({ name: "RouterLink" });
    expect(links).toHaveLength(1);
    expect(links[0].props("to")).toBe("/owner/profile?tab=theme");
    // Steps-left copy appears once (header), not duplicated by a banner.
    expect(wrapper.text().match(/setupStepsLeft/g)).toHaveLength(1);
  });

  // Core-complete hides the whole card, so no next-step marker either.
  it("core-complete shows no next step", async () => {
    useTenantStore().$patch({
      meta: {
        profile: {
          menu_only_mode: true,
          is_menu_published: true,
          whatsapp: "0612345678",
        },
      },
    });
    api.get.mockImplementation(
      routes({
        "/analytics/summary/": Promise.resolve({
          data: { days: 30, counts: { order_handoff_click: 3 } },
        }),
      })
    );

    wrapper = mountReadiness();
    await flushPromises();
    await flushPromises();

    expect(wrapper.findAll('[data-next-step="true"]')).toHaveLength(0);
    expect(wrapper.text()).not.toContain("ownerHome.setupNextStep");
  });

  // Everything but publish done: card shows, publish IS the next step,
  // and the score is 86% / 1 left — never 100% on an invisible menu.
  it("all but publish done (unpublished) marks publish as next step", async () => {
    useTenantStore().$patch({
      meta: {
        profile: {
          is_menu_published: false,
          logo_url: "https://cdn.example/logo.png",
          hero_url: "https://cdn.example/hero.jpg",
          tagline: "Wood-fired since 1998",
          description: "Family restaurant in the medina.",
          whatsapp: "0612345678",
        },
      },
    });
    api.get.mockImplementation(
      routes({
        "/owner/orders/": Promise.resolve({
          data: { results: [{ id: 1 }], total: 1 },
        }),
      })
    );

    wrapper = mountReadiness();
    await flushPromises();
    await flushPromises();

    expect(wrapper.text()).toContain("86%");
    expect(wrapper.text()).not.toContain("100%");
    const nextCards = wrapper.findAll('[data-next-step="true"]');
    expect(nextCards).toHaveLength(1);
    expect(nextCards[0].text()).toContain("ownerHome.setupStepPublish");
    const links = nextCards[0].findAllComponents({ name: "RouterLink" });
    expect(links[0].props("to")).toBe("/owner/profile?tab=publish");
  });

  // Hub variant: ONE list with done/next/missing rows, still shown when
  // settled (permanent map), first-order row anchors to the QR card and
  // keeps analytics as a secondary link.
  it("hub variant renders single list and stays visible when settled", async () => {
    useTenantStore().$patch({
      meta: {
        profile: {
          menu_only_mode: true,
          is_menu_published: true,
          logo_url: "https://cdn.example/logo.png",
          hero_url: "https://cdn.example/hero.jpg",
          tagline: "Wood-fired since 1998",
          description: "Family restaurant in the medina.",
          whatsapp: "0612345678",
        },
      },
    });
    api.get.mockImplementation(
      routes({
        "/analytics/summary/": Promise.resolve({
          data: { days: 30, counts: { order_handoff_click: 0 }, orders_started_ever: 2 },
        }),
      })
    );

    wrapper = mount(OwnerDashboardReadiness, {
      props: { hub: true },
      global: { stubs: { RouterLink: RouterLinkStub } },
    });
    await flushPromises();
    await flushPromises();

    // Settled (all seven done incl. ever-handoff) yet hub list shows.
    expect(wrapper.text()).toContain("100%");
    const rows = wrapper.findAll('[data-testid^="menu-pro-step-"]');
    expect(rows).toHaveLength(7);
    expect(rows.map((r) => r.attributes("data-testid"))).toEqual([
      "menu-pro-step-product",
      "menu-pro-step-logo",
      "menu-pro-step-design",
      "menu-pro-step-about",
      "menu-pro-step-whatsapp",
      "menu-pro-step-publish",
      "menu-pro-step-firstOrder",
    ]);
    expect(wrapper.findAll('[data-next-step="true"]')).toHaveLength(0);
    const firstOrder = wrapper.find('[data-testid="menu-pro-step-firstOrder"]');
    expect(firstOrder.find('a[href="#menu-pro-qr"]').exists()).toBe(true);
    const secondary = firstOrder
      .findAllComponents({ name: "RouterLink" })
      .map((l) => l.props("to"));
    expect(secondary).toContain("/owner/menu-analytics");
    // Product row uses the import-door mapping on P1.
    const productLinks = wrapper
      .find('[data-testid="menu-pro-step-product"]')
      .findAllComponents({ name: "RouterLink" })
      .map((l) => l.props("to"));
    expect(productLinks).toContain("/owner/menu-pro/import");
  });
});
