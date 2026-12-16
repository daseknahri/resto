/**
 * Mount test for OwnerMenuAnalytics.vue (menu-only renewal proof, 16 Dec
 * completion fixes 2): scans/menu views, WhatsApp orders started, join
 * funnel, CSV export. Runs real setup() + onMounted against a mocked
 * aggregate summary (counts only — no customer data in this surface).
 */
import { describe, it, expect, vi, beforeEach } from "vitest";
import { shallowMount, flushPromises } from "@vue/test-utils";
import { setActivePinia, createPinia } from "pinia";

vi.mock("../../composables/useI18n", () => ({
  useI18n: () => ({
    t: (k, p) => (p ? `${k}(${JSON.stringify(p)})` : k),
    formatDateTime: (v) => String(v),
    currentLocale: { value: "fr" },
  }),
}));

let _summary = {};
let _fail = false;
vi.mock("../../lib/api", () => ({
  extractApiErrorMessage: (err, fallback = "") => fallback,
  default: {
    get: vi.fn(() =>
      _fail ? Promise.reject(new Error("down")) : Promise.resolve({ data: _summary })
    ),
    post: vi.fn(() => Promise.resolve({ data: {} })),
  },
}));

import OwnerMenuAnalytics from "../OwnerMenuAnalytics.vue";

const mountPage = () =>
  shallowMount(OwnerMenuAnalytics, {
    global: { stubs: { AppIcon: true } },
  });

describe("OwnerMenuAnalytics — menu-only renewal proof", () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    _fail = false;
    _summary = {
      days: 30,
      counts: {
        menu_view: 200,
        dish_view: 80,
        order_handoff_click: 25,
        join_prompt_view: 20,
        join_prompt_click: 6,
        join_complete: 4,
      },
      top_dishes: [{ dish_slug: "couscous", count: 12 }],
      top_categories: [],
    };
    vi.clearAllMocks();
  });

  it("renders views, orders started, rate, join funnel and top dishes", async () => {
    const wrapper = mountPage();
    await flushPromises();
    const text = wrapper.text();
    expect(text).toContain("menuAnalytics.renewalTitle");
    expect(text).toContain('"views":200');
    expect(text).toContain('"orders":25');
    expect(text).toContain("12.5%");
    expect(text).toContain("menuAnalytics.joinTitle");
    expect(text).toContain("couscous");
    expect(text).not.toContain("menuAnalytics.emptyState");
  });

  it("empty period shows the QR empty state, not false zeros as proof", async () => {
    _summary = { days: 30, counts: {}, top_dishes: [], top_categories: [] };
    const wrapper = mountPage();
    await flushPromises();
    expect(wrapper.text()).toContain("menuAnalytics.emptyState");
  });

  it("fetch failure shows error + retry instead of a blank page", async () => {
    _fail = true;
    const wrapper = mountPage();
    await flushPromises();
    expect(wrapper.text()).toContain("menuAnalytics.loadFailed");
    expect(wrapper.text()).toContain("common.retry");
  });
});
