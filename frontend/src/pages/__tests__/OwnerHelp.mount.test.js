/**
 * Mount test for OwnerHelp.vue (menu-only help basics, 16 Dec completion
 * fixes 2): six topics, each linking to the right owner screen.
 */
import { describe, it, expect, vi, beforeEach } from "vitest";
import { shallowMount, flushPromises } from "@vue/test-utils";
import { setActivePinia, createPinia } from "pinia";

vi.mock("../../composables/useI18n", () => ({
  useI18n: () => ({
    t: (k, p) => (p ? `${k}(${JSON.stringify(p)})` : k),
    currentLocale: { value: "fr" },
  }),
}));

vi.mock("../../lib/api", () => ({
  extractApiErrorMessage: (err, fallback = "") => fallback,
  default: {
    get: vi.fn(() => Promise.resolve({ data: {} })),
    post: vi.fn(() => Promise.resolve({ data: {} })),
  },
}));

import { useTenantStore } from "../../stores/tenant";
import OwnerHelp from "../OwnerHelp.vue";

const mountPage = () =>
  shallowMount(OwnerHelp, {
    global: {
      stubs: {
        AppIcon: true,
        RouterLink: {
          name: "RouterLink",
          props: ["to"],
          template: "<a :data-to='JSON.stringify(to)'><slot /></a>",
        },
      },
    },
  });

describe("OwnerHelp — menu-only basics", () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    vi.clearAllMocks();
  });

  it("renders all six topics with CTAs", async () => {
    const wrapper = mountPage();
    await flushPromises();
    const text = wrapper.text();
    for (const key of ["editDish", "availability", "publish", "qrPrint", "whatsapp", "analytics"]) {
      expect(text).toContain(`ownerHelp.${key}Title`);
      expect(text).toContain(`ownerHelp.${key}Cta`);
    }
  });

  it("publish topic lands on the publish tab and QR topic on the Menu Pro hub", async () => {
    const wrapper = mountPage();
    await flushPromises();
    const html = wrapper.html();
    expect(html).toContain("owner-profile");
    expect(html).toContain("publish");
    expect(html).toContain("owner-menu-pro");
  });

  it("menu-only analytics topic links to menu analytics, full POS to analytics", async () => {
    const tenant = useTenantStore();
    tenant.meta = { profile: { menu_only_mode: true } };
    let wrapper = mountPage();
    await flushPromises();
    expect(wrapper.html()).toContain("owner-menu-analytics");

    setActivePinia(createPinia());
    wrapper = mountPage();
    await flushPromises();
    expect(wrapper.html()).toContain("owner-analytics");
    expect(wrapper.html()).not.toContain("owner-menu-analytics");
  });
});
