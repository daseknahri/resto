// Heavy58-A UI (26 Dec 2026) — fresh area not covered by heavy49-57-A:
// SuperAppHub customer rails + useCustomerActivity stale-async/identity
// races (overlapping force loads, sign-in after mount, sign-out/identity
// switch with requests in flight, rail retry re-entry/stale overwrite).
import { describe, expect, it, vi, beforeEach } from "vitest";
import { mount, flushPromises } from "@vue/test-utils";
import { setActivePinia, createPinia } from "pinia";
import { ref } from "vue";

const getQ = [];
const postQ = [];
const defer = (q, entry) => new Promise((res, rej) => q.push({ ...entry, res, rej }));
vi.mock("../../lib/api", () => ({
  extractApiErrorMessage: (err, fallback = "") => fallback,
  default: {
    get: vi.fn((url, opts) => defer(getQ, { url, opts })),
    post: vi.fn((url, body) => defer(postQ, { url, body })),
    delete: vi.fn((url, opts) => defer(postQ, { url, opts })),
  },
}));
vi.mock("../../composables/useI18n", () => ({
  useI18n: () => ({
    t: (k, p) => (p ? `${k}(${JSON.stringify(p)})` : k),
    formatPrice: (n) => `${Number(n).toFixed(2)} MAD`,
    currentLocale: { value: "en" },
  }),
}));
vi.mock("../../composables/useCustomerPush", () => ({
  useCustomerPush: () => ({
    supported: ref(false),
    permission: ref("default"),
    subscribed: ref(false),
    loading: ref(false),
    subscribe: vi.fn(),
    autoRestore: vi.fn(),
  }),
}));
vi.mock("vue-router", () => ({
  RouterLink: { name: "RouterLink", props: ["to"], template: "<a><slot /></a>" },
}));

import SuperAppHub from "../../pages/SuperAppHub.vue";
import { useCustomerActivity } from "../../composables/useCustomerActivity";
import { useCustomerStore } from "../../stores/customer";

const take = (frag) => {
  const i = getQ.findIndex((e) => e.url.includes(frag));
  if (i < 0) throw new Error(`no queued GET ${frag}; queued: ${getQ.map((e) => e.url).join(", ")}`);
  return getQ.splice(i, 1)[0];
};
const has = (frag) => getQ.some((e) => e.url.includes(frag));

const activityPayloads = (tag) => ({
  "/customer/services/": { data: { services: { food: { count: 1, last_activity: "2026-12-01T00:00:00Z", enabled: true } } } },
  "/customer/active/": { data: { orders: [{ order_number: tag, status: "preparing", restaurant_slug: "x", restaurant_name: `Resto ${tag}` }], ride: null, package: null } },
  "/rides/history/": { data: [] },
  "/customer/orders/?page=1": { data: { orders: [{ order_number: tag, status: "completed" }] } },
});
const resolveActivity = (tag) => {
  const p = activityPayloads(tag);
  // orders/?page=1 must be taken before orders/all checks elsewhere; exact frags here
  take("/customer/services/").res(p["/customer/services/"]);
  take("/customer/active/").res(p["/customer/active/"]);
  take("/rides/history/").res(p["/rides/history/"]);
  take("/customer/orders/?page=1").res(p["/customer/orders/?page=1"]);
};

const mountHub = () => mount(SuperAppHub, {
  global: { stubs: { AppIcon: true, RoleSwitcher: true, CustomerAuthModal: true } },
});
const recentPayload = (name, slug) => ({ data: { orders: [{ restaurant_slug: slug, restaurant_name: name, status: "completed" }] } });
const businessesPayload = (name, slug, fav = false) => ({
  data: { businesses: [{ tenant_id: 7, restaurant_slug: slug, restaurant_name: name, order_count: 2, is_favorite: fav }] },
});

describe("Heavy58aUi useCustomerActivity stale loads", () => {
  beforeEach(() => { getQ.length = 0; postQ.length = 0; setActivePinia(createPinia()); });

  it("a stale overlapping load cannot overwrite the newer load", async () => {
    const a = useCustomerActivity();
    const first = a.load();
    const second = a.load({ force: true });
    // Hold the stale (first) request set, resolve the newer force load
    // first, then let the stale set land last.
    const stale = [take("/customer/services/"), take("/customer/active/"), take("/rides/history/"), take("/customer/orders/?page=1")];
    resolveActivity("NEW");
    await flushPromises();
    const p = activityPayloads("OLD");
    stale[0].res(p["/customer/services/"]);
    stale[1].res(p["/customer/active/"]);
    stale[2].res(p["/rides/history/"]);
    stale[3].res(p["/customer/orders/?page=1"]);
    await Promise.all([first, second]);
    expect(a.activeItems.value.orders[0].order_number).toBe("NEW");
    expect(a.loading.value).toBe(false);
  });

  it("loading stays true while the newest load is still in flight", async () => {
    const a = useCustomerActivity();
    const first = a.load();
    const second = a.load({ force: true });
    resolveActivity("FIRST"); // resolves the first (stale) set
    await flushPromises();
    expect(a.loading.value).toBe(true);
    resolveActivity("SECOND");
    await Promise.all([first, second]);
    expect(a.loading.value).toBe(false);
    expect(a.activeItems.value.orders[0].order_number).toBe("SECOND");
  });

  it("a stale load failing after the newer load succeeds sets no errors", async () => {
    const a = useCustomerActivity();
    const first = a.load();
    const second = a.load({ force: true });
    // Resolve the newer set: it is the second queued set, so first
    // drain the stale set into holders, resolve newer, then reject stale.
    const stale = [take("/customer/services/"), take("/customer/active/"), take("/rides/history/"), take("/customer/orders/?page=1")];
    resolveActivity("NEW");
    await flushPromises();
    for (const e of stale) e.rej(new Error("boom"));
    await Promise.all([first, second]);
    expect(a.errors.value).toEqual({ services: null, active: null, ride: null, orders: null });
    expect(a.loadFailed.value).toBe(false);
    expect(a.activeItems.value.orders[0].order_number).toBe("NEW");
  });

  it("reset() invalidates an in-flight load and clears state", async () => {
    const a = useCustomerActivity();
    expect(typeof a.reset).toBe("function");
    const pending = a.load();
    a.reset();
    resolveActivity("GHOST");
    await pending;
    expect(a.activeItems.value.orders).toEqual([]);
    expect(a.serviceActivity.value).toEqual({});
    expect(a.errors.value).toEqual({ services: null, active: null, ride: null, orders: null });
    expect(a.loading.value).toBe(false);
    // Not marked loaded: a plain load() fetches again.
    const again = a.load();
    expect(has("/customer/active/")).toBe(true);
    resolveActivity("BACK");
    await again;
    expect(a.activeItems.value.orders[0].order_number).toBe("BACK");
  });
});

describe("Heavy58aUi SuperAppHub identity + rail retries", () => {
  beforeEach(() => { getQ.length = 0; postQ.length = 0; setActivePinia(createPinia()); localStorage.clear(); });

  it("signing in from the hub loads the customer rails", async () => {
    const store = useCustomerStore();
    store.loaded = true; // guest session already resolved
    const w = mountHub();
    await flushPromises();
    expect(has("/customer/active/")).toBe(false);
    store.setCustomer({ id: 1, name: "Amina" });
    await flushPromises();
    expect(has("/customer/active/")).toBe(true);
    resolveActivity("S1");
    await flushPromises();
    take("/customer/orders/all/").res(recentPayload("Recent Place", "recent-place"));
    await flushPromises();
    take("/customer/businesses/").res(businessesPayload("Biz Place", "biz-place"));
    await flushPromises();
    expect(w.text()).toContain("Resto S1");
    expect(w.text()).toContain("Recent Place");
    expect(w.text()).toContain("Biz Place");
  });

  it("an in-flight rail for the previous customer never lands under the next", async () => {
    const store = useCustomerStore();
    store.loaded = true;
    store.setCustomer({ id: 1, name: "First" });
    const w = mountHub();
    await flushPromises();
    resolveActivity("A1");
    await flushPromises();
    // Recent rail for customer 1 stays in flight; sign out, then in as 2.
    const staleRecent = take("/customer/orders/all/");
    store.setCustomer(null);
    await flushPromises();
    store.setCustomer({ id: 2, name: "Second" });
    await flushPromises();
    // Customer 2's activity load must be issued fresh.
    expect(has("/customer/active/")).toBe(true);
    resolveActivity("B2");
    await flushPromises();
    // The stale customer-1 recent response lands now — must be dropped.
    staleRecent.res(recentPayload("First Customer Place", "first-place"));
    await flushPromises();
    if (has("/customer/orders/all/")) {
      take("/customer/orders/all/").res({ data: { orders: [] } });
      await flushPromises();
    }
    if (has("/customer/businesses/")) {
      take("/customer/businesses/").res({ data: { businesses: [] } });
      await flushPromises();
    }
    expect(w.text()).not.toContain("First Customer Place");
    expect(w.text()).toContain("Resto B2");
  });

  it("order-again retry is busy-locked and cannot double-fire", async () => {
    const store = useCustomerStore();
    store.loaded = true;
    store.setCustomer({ id: 1, name: "Amina" });
    const w = mountHub();
    await flushPromises();
    resolveActivity("R1");
    await flushPromises();
    take("/customer/orders/all/").rej(new Error("boom"));
    await flushPromises();
    take("/customer/businesses/").res({ data: { businesses: [] } });
    await flushPromises();
    const retry = w.findAll("button").find((b) => b.text() === "common.retry");
    expect(retry).toBeTruthy();
    await retry.trigger("click");
    await flushPromises();
    // While the retry flies the button stays, disabled, and a second
    // activation issues no second request.
    const retry2 = w.findAll("button").find((b) => b.text() === "common.retry");
    expect(retry2).toBeTruthy();
    expect(retry2.attributes("disabled")).toBeDefined();
    retry2.element.click();
    await flushPromises();
    expect(getQ.filter((e) => e.url.includes("/customer/orders/all/"))).toHaveLength(1);
    take("/customer/orders/all/").res(recentPayload("Back Place", "back-place"));
    await flushPromises();
    expect(w.text()).toContain("Back Place");
  });

  it("my-businesses retry is busy-locked and cannot double-fire", async () => {
    const store = useCustomerStore();
    store.loaded = true;
    store.setCustomer({ id: 1, name: "Amina" });
    const w = mountHub();
    await flushPromises();
    resolveActivity("R2");
    await flushPromises();
    take("/customer/orders/all/").res({ data: { orders: [] } });
    await flushPromises();
    take("/customer/businesses/").rej(new Error("boom"));
    await flushPromises();
    const retry = w.findAll("button").find((b) => b.text() === "common.retry");
    expect(retry).toBeTruthy();
    await retry.trigger("click");
    await flushPromises();
    const retry2 = w.findAll("button").find((b) => b.text() === "common.retry");
    expect(retry2).toBeTruthy();
    expect(retry2.attributes("disabled")).toBeDefined();
    retry2.element.click();
    await flushPromises();
    expect(getQ.filter((e) => e.url.includes("/customer/businesses/"))).toHaveLength(1);
    take("/customer/businesses/").res(businessesPayload("Biz Back", "biz-back"));
    await flushPromises();
    expect(w.text()).toContain("Biz Back");
  });
});
