/**
 * Mount smoke test for OwnerMenuBuilder.vue (the owner's menu-builder shell, ~424 lines).
 *
 * WHY: the app's recurring production bug class is "a page white-screens on load
 * because a setup()-time error (TDZ, undefined-map access, bad import) was never
 * caught by a test". This page is exposed to it: its setup() wires several
 * composables + two Pinia stores, and its template eagerly evaluates a
 * `draftDishCount` computed that does `Object.values(menuStore.dishes).flat()...`
 * on first render (via the dishes-tab badge in the tabs v-for). Mounting the real
 * setup() here makes any such crash fail CI instead of in production.
 *
 * NOTE ON API: unlike most owner pages, OwnerMenuBuilder has NO onMounted and
 * fires NO api GET at mount, and since the A1 declutter (30 Dec 2026) it makes
 * no import POST either - importing lives on the Menu Pro import page
 * (draft-first), reached via the toolbar's secondary import link. So there is
 * no mount-time network to drive; the "loaded" state is seeded into the REAL
 * menu store (dishes) instead. The category/dish LISTS are rendered by child
 * components (StepCategories / StepDishes / OwnerInventory) which shallowMount
 * stubs; the page's OWN data-driven template output is the draft-count badge,
 * so that is the loaded assertion.
 *
 * Pattern-faithful to pages/__tests__/OwnerHome.mount.test.js +
 * MarketplaceMenuPage.mount.test.js:
 *   - shallowMount (auto-stubs AppIcon and the dynamic <component :is> tab
 *     bodies: StepSuperCategories/StepCategories/StepDishes/OwnerInventory)
 *   - real pinia (menu + toast stores run for real)
 *   - useI18n + useVocabulary + vue-router mocked; lib/api mocked
 *
 * RouterLink is stubbed to render its string `to` as href (the import link)
 * and no href for named-route objects (the guide link), so href pins are real.
 * No intervals/observers/WebSocket/scrollIntoView run at mount, so no timer
 * cleanup is strictly required; afterEach unmount is kept for hygiene.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { shallowMount, flushPromises } from "@vue/test-utils";
import { setActivePinia, createPinia } from "pinia";

// useI18n destructure in the page is `{ t }` ONLY.
vi.mock("../../composables/useI18n", () => ({
  useI18n: () => ({
    t: (k, p) => (p ? `${k}(${JSON.stringify(p)})` : k),
  }),
}));

// The page destructures `{ itemPlural, groupPlural }` (both computed refs) — mock
// them as plain { value } so the tabs computed + h2 title render deterministically
// without dragging in the tenant store. Mirrors MarketplaceMenuPage's useVocabulary mock.
const vocabState = vi.hoisted(() => ({ item: "Items", group: "Categories" }));
vi.mock("../../composables/useVocabulary", () => ({
  useVocabulary: () => ({
    itemPlural: { value: vocabState.item },
    groupPlural: { value: vocabState.group },
  }),
}));

// lib/api: the builder itself no longer posts imports (A1 declutter); child
// stores/components still pull the module in. Mock the whole surface so the
// real axios instance never loads.
vi.mock("../../lib/api", () => ({
  // shared canonical extractor (added to lib/api; mock returns the fallback)
  extractApiErrorMessage: (err, fallback = "") => fallback,
  default: {
    get: vi.fn(() => Promise.resolve({ data: {} })),
    post: vi.fn(() => Promise.resolve({ data: {} })),
    patch: vi.fn(() => Promise.resolve({ data: {} })),
    delete: vi.fn(() => Promise.resolve({ data: {} })),
    defaults: { baseURL: "/api" },
  },
}));

// The page imports { useRoute, useRouter } from vue-router. route.query.tab is
// read at setup (defaults to "dishes"); router.replace only fires on a tab click.
vi.mock("vue-router", () => ({
  useRoute: () => ({ params: {}, query: {} }),
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
}));

import OwnerMenuBuilder from "../OwnerMenuBuilder.vue";
import { useMenuStore } from "../../stores/menu";

const mountBuilder = () =>
  shallowMount(OwnerMenuBuilder, {
    global: {
      stubs: {
        RouterLink: {
          props: { to: { type: [String, Object], default: "" } },
          template: '<a :href="typeof to === \'string\' ? to : undefined"><slot /></a>',
        },
        Transition: { template: "<slot />" },
        Teleport: { template: "<slot />" },
      },
    },
  });

describe("OwnerMenuBuilder — mount smoke", () => {
  let wrapper;

  beforeEach(() => {
    // Menu store touches the staleCache (localStorage-backed) lib on its fetch
    // paths; clear it so no cross-test bleed even though this page never fetches.
    vocabState.item = "Items"; vocabState.group = "Categories";
    localStorage.clear();
    setActivePinia(createPinia());
    vi.clearAllMocks();
  });

  afterEach(() => {
    if (wrapper) wrapper.unmount();
    wrapper = undefined;
  });

  // ── (1) empty / default mount ─────────────────────────────────────────────
  // The core guard: real setup() + first render (tabs v-for, draftDishCount over
  // an empty dishes map, the toolbar) must not throw with default/empty state.
  it("mounts with empty/default state without a setup() crash", async () => {
    expect(() => {
      wrapper = mountBuilder();
    }).not.toThrow();

    await flushPromises();
    expect(wrapper.exists()).toBe(true);
    // Own-template, own-namespace anchor: the always-rendered "Import CSV" toolbar
    // control → t("ownerMenuBuilder.importCsv"). The mocked t echoes the key.
    expect(wrapper.text()).toContain("menuPro.openHub");
  });

  // ── (2) loaded state: unpublished dishes in the store → draft badge ────────
  // Seeds the REAL menu store so draftDishCount > 0, exercising the page's own
  // data-driven template branch (the dishes-tab draft badge in the tabs v-for).
  it("mounts with loaded menu data (unpublished dishes) and renders the draft badge", async () => {
    const menuStore = useMenuStore();
    // One published + one hidden dish across a category → draftDishCount === 1.
    menuStore.dishes = {
      starters: [
        { id: 1, name: "Tagine", is_published: true },
        { id: 2, name: "Couscous", is_published: false },
      ],
    };

    expect(() => {
      wrapper = mountBuilder();
    }).not.toThrow();

    await flushPromises();
    expect(wrapper.exists()).toBe(true);
    // Loaded assertion: the draft badge only renders when draftDishCount > 0.
    // Its aria-label is t("ownerMenuBuilder.draftBadgeLabel", { count }) and its
    // text is the count itself.
    expect(wrapper.html()).toContain("ownerMenuBuilder.draftBadgeLabel");
    expect(wrapper.text()).toContain("menuPro.openHub");
  });
});


describe("OwnerMenuBuilder - menu-only hides inventory tab (16 Dec)", () => {
  beforeEach(() => { vocabState.item = "Items"; vocabState.group = "Categories"; localStorage.clear(); setActivePinia(createPinia()); vi.clearAllMocks(); });
  it("full product shows inventory tab; menu-only does not", async () => {
    const { useTenantStore } = await import("../../stores/tenant");
    let w = mountBuilder();
    await flushPromises();
    expect(w.text()).toContain("inventory.tab");
    w.unmount();
    useTenantStore().$patch({ meta: { profile: { menu_only_mode: true } } });
    w = mountBuilder();
    await flushPromises();
    expect(w.text()).not.toContain("inventory.tab");
    w.unmount();
  });

  // Amin fitting: the 6-step setup checklist mounts on the P1 landing
  // (menu builder) for menu-only tenants only — P2/P3 keep it on OwnerHome
  // and must not double-fetch from the builder.
  it("mounts the setup checklist for menu-only, not for full product", async () => {
    const { useTenantStore } = await import("../../stores/tenant");
    let w = mountBuilder();
    await flushPromises();
    expect(w.findComponent({ name: "OwnerDashboardReadiness" }).exists()).toBe(false);
    w.unmount();
    useTenantStore().$patch({ meta: { profile: { menu_only_mode: true } } });
    w = mountBuilder();
    await flushPromises();
    expect(w.findComponent({ name: "OwnerDashboardReadiness" }).exists()).toBe(true);
    w.unmount();
  });
});

// Declutter (lane A A1, 30 Dec 2026): one primary guide door + one preview;
// Modeles/Photo/CSV duplicate doors deleted (they live on the Menu Pro
// import page, draft-first); QR/renewal/upgrade below the editor.
describe("OwnerMenuBuilder - declutter (A1)", () => {
  let wrapper;
  beforeEach(() => { vocabState.item = "Items"; vocabState.group = "Categories"; localStorage.clear(); setActivePinia(createPinia()); vi.clearAllMocks(); });
  afterEach(() => { if (wrapper) wrapper.unmount(); wrapper = undefined; });

  it("guide is the single primary door, preview single, no duplicate import doors, editor reachable", async () => {
    wrapper = mountBuilder();
    await flushPromises();
    const guide = wrapper.find('[data-testid="menu-pro-open"]');
    expect(guide.exists()).toBe(true);
    expect(guide.classes()).toContain("ui-btn-primary");
    expect(wrapper.findAll('[data-testid="menu-pro-open"]')).toHaveLength(1);
    const preview = wrapper.findAll('[data-testid="menu-builder-preview"]');
    expect(preview).toHaveLength(1);
    expect(preview[0].attributes("href")).toBe("/browse");
    // Guide stays the SOLE primary; import is one quiet secondary text link
    // straight to the import page (all tiers - verifier P1 defect fix).
    expect(wrapper.findAll(".ui-btn-primary")).toHaveLength(1);
    const importLinks = wrapper.findAll('[data-testid="menu-builder-import"]');
    expect(importLinks).toHaveLength(1);
    expect(importLinks[0].attributes("href")).toBe("/owner/menu-pro/import");
    expect(importLinks[0].classes()).not.toContain("ui-btn-primary");
    expect(importLinks[0].text()).toContain("menuProImport.doorsLabel");
    for (const key of ["ownerTemplates.button", "photoImport.button", "ownerMenuBuilder.importCsv"]) {
      expect(wrapper.text()).not.toContain(key);
    }
    // Editor surface intact: tabs + tabpanel.
    expect(wrapper.find('[role="tabpanel"]').exists()).toBe(true);
    expect(wrapper.findAll('[role="tab"]').length).toBeGreaterThanOrEqual(3);
    expect(wrapper.text()).toContain("Categories");
    expect(wrapper.text()).toContain("Items");
  });

  it("menu-only (P1): checklist above editor, QR/renewal/upgrade below it", async () => {
    const { useTenantStore } = await import("../../stores/tenant");
    useTenantStore().$patch({ meta: { profile: { menu_only_mode: true } } });
    wrapper = mountBuilder();
    await flushPromises();
    const html = wrapper.html();
    const panel = html.indexOf('id="owner-mb-panel');
    expect(panel).toBeGreaterThan(-1);
    expect(html.indexOf("owner-dashboard-readiness")).toBeGreaterThan(-1);
    expect(html.indexOf("owner-dashboard-readiness")).toBeLessThan(panel);
    for (const stub of ["menu-qr-card", "menu-only-renewal-card", "product-upgrade-card"]) {
      expect(html.indexOf(stub), stub).toBeGreaterThan(panel);
    }
    expect(wrapper.findComponent({ name: "MenuQrCard" }).exists()).toBe(true);
    const p1Import = wrapper.findAll('[data-testid="menu-builder-import"]');
    expect(p1Import).toHaveLength(1);
    expect(p1Import[0].attributes("href")).toBe("/owner/menu-pro/import");
    expect(wrapper.findAll('[data-testid="menu-pro-open"]')).toHaveLength(1);
    expect(wrapper.findAll(".ui-btn-primary")).toHaveLength(1);
    expect(wrapper.findAll('[data-testid="menu-builder-preview"]')).toHaveLength(1);
  });

  it("P2/P3 (growth/pro): inventory tab kept, no checklist/renewal/upgrade, QR below editor", async () => {
    const { useTenantStore } = await import("../../stores/tenant");
    for (const tier of ["growth", "pro"]) {
      localStorage.clear(); setActivePinia(createPinia());
      useTenantStore().$patch({ meta: { profile: { menu_only_mode: false } }, entitlements: { tier_code: tier } });
      const w = mountBuilder();
      await flushPromises();
      expect(w.text(), tier).toContain("inventory.tab");
      expect(w.findComponent({ name: "OwnerDashboardReadiness" }).exists(), tier).toBe(false);
      expect(w.findComponent({ name: "MenuOnlyRenewalCard" }).exists(), tier).toBe(false);
      expect(w.findComponent({ name: "ProductUpgradeCard" }).exists(), tier).toBe(false);
      const html = w.html();
      expect(html.indexOf("menu-qr-card"), tier).toBeGreaterThan(html.indexOf('id="owner-mb-panel'));
      expect(w.findAll('[data-testid="menu-builder-preview"]'), tier).toHaveLength(1);
      expect(w.findAll('[data-testid="menu-pro-open"]'), tier).toHaveLength(1);
      expect(w.findAll(".ui-btn-primary"), tier).toHaveLength(1);
      const tierImport = w.findAll('[data-testid="menu-builder-import"]');
      expect(tierImport, tier).toHaveLength(1);
      expect(tierImport[0].attributes("href"), tier).toBe("/owner/menu-pro/import");
      for (const key of ["ownerTemplates.button", "photoImport.button", "ownerMenuBuilder.importCsv"]) {
        expect(w.text(), tier).not.toContain(key);
      }
      w.unmount();
    }
  });

  it("shop/Magic vocabulary: Products/Sections tabs, import link still single", async () => {
    vocabState.item = "Products"; vocabState.group = "Sections";
    const { useTenantStore } = await import("../../stores/tenant");
    useTenantStore().$patch({ meta: { profile: { menu_only_mode: false } } });
    wrapper = mountBuilder();
    await flushPromises();
    expect(wrapper.text()).toContain("Products");
    expect(wrapper.text()).toContain("Sections");
    expect(wrapper.text()).not.toContain("Items");
    const shopImport = wrapper.findAll('[data-testid="menu-builder-import"]');
    expect(shopImport).toHaveLength(1);
    expect(shopImport[0].attributes("href")).toBe("/owner/menu-pro/import");
  });
});
