// Heavy52-A UI (25 Dec 2026) — carried residuals from heavy51-A:
// AdminConsole fetch-stale family (leads/audit/alerts/upgrade/plan-flags/
// jobs had no sequence guards — a slow earlier response overwrote the
// newer list; live-orders + delivery-pricing modals had no switch guard —
// slow tenant A overwrote tenant B's orders/form, and a delivery save
// completion closed tenant B's drawer; tenant-lifecycle + plan-flag
// confirms were unarmed, busy flag set only after the dialog) and
// WaiterPage void/comp (void in flight did not block comp on the same
// item and vice versa), fireCourse/markTableStatus single-lock overwrite
// across orders/tables, markRefundHandedBack double-tap.
import { describe, expect, it, vi, beforeEach, afterEach } from "vitest";
import { shallowMount, flushPromises } from "@vue/test-utils";
import { setActivePinia, createPinia } from "pinia";

const adminGetQ = [];
const adminMutQ = [];
const apiMutQ = [];
let waiterOrders = [];
let waiterTables = [];
const defer = (q, url) => new Promise((res, rej) => q.push({ url, res, rej }));
vi.mock("../../lib/api", () => ({
  extractApiErrorMessage: (err, fallback = "") => fallback,
  default: {
    get: vi.fn((url) => {
      if (url.includes("/staff/orders/")) return Promise.resolve({ data: { count: waiterOrders.length, results: waiterOrders } });
      if (url.includes("/staff/tables/")) return Promise.resolve({ data: waiterTables });
      return Promise.resolve({ data: {} });
    }),
    post: vi.fn((url) => defer(apiMutQ, url)),
    patch: vi.fn((url) => defer(apiMutQ, url)),
    put: vi.fn((url) => defer(apiMutQ, url)),
    delete: vi.fn((url) => defer(apiMutQ, url)),
  },
}));
vi.mock("../../lib/adminApi", () => ({
  default: {
    get: vi.fn((url) => defer(adminGetQ, url)),
    post: vi.fn((url) => defer(adminMutQ, url)),
    patch: vi.fn((url) => defer(adminMutQ, url)),
    put: vi.fn((url) => defer(adminMutQ, url)),
    delete: vi.fn((url) => defer(adminMutQ, url)),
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
const confirmQ = [];
const confirmMock = vi.fn(() => defer(confirmQ, "confirm"));
vi.mock("../../composables/useConfirmModal", () => ({
  useConfirmModal: () => ({ confirm: confirmMock }),
}));
const promptQ = [];
const promptMock = vi.fn(() => defer(promptQ, "prompt"));
vi.mock("../../composables/usePromptModal", () => ({
  usePromptModal: () => ({ prompt: promptMock }),
}));
vi.mock("../../composables/useFocusTrap", () => ({ useFocusTrap: () => {} }));
vi.mock("../../lib/idempotency", () => ({ newIdempotencyKey: () => "test-idem-key" }));
vi.mock("../../lib/qr", () => ({ loadQRCode: vi.fn() }));

import api from "../../lib/api";
import adminApi from "../../lib/adminApi";
import AdminConsole from "../../pages/AdminConsole.vue";
import WaiterPage from "../../pages/WaiterPage.vue";
import { useSessionStore } from "../../stores/session";

const btns = (w, text) => w.findAll("button").filter((b) => b.text().trim() === text);
const btn = (w, text) => btns(w, text)[0];
let wrappers = [];
const track = (w) => { wrappers.push(w); return w; };
const stubs = {
  Teleport: { template: "<slot />" },
  Transition: { template: "<slot />" },
  RouterLink: { template: "<a><slot /></a>" },
};

beforeEach(() => {
  adminGetQ.length = 0; adminMutQ.length = 0; apiMutQ.length = 0;
  confirmQ.length = 0; promptQ.length = 0;
  waiterOrders = []; waiterTables = [];
  document.body.innerHTML = "";
  localStorage.clear();
  setActivePinia(createPinia());
  vi.clearAllMocks();
});
afterEach(() => { wrappers.forEach((w) => w.unmount()); wrappers = []; });

// ── AdminConsole ────────────────────────────────────────────────────────────
const gets = (frag) => adminGetQ.filter((e) => e.url.includes(frag));
const lead = (id, name) => ({ id, name, status: "new", email: `${name}@x.io`, phone: "0600", source: "web", notes: "" });
const tenant = (id, name) => ({
  id, name, slug: name.toLowerCase(), lifecycle_status: "active", plan_code: "pro",
  plan_name: "Pro", owner_email: `${name}@x.io`, created_at: "2026-12-01T00:00:00Z",
});
const mountConsole = async ({ leads = [], upgrade = [] } = {}) => {
  const w = track(shallowMount(AdminConsole, { global: { stubs } }));
  await flushPromises();
  gets("/leads/")[0].res({ data: leads });
  gets("/admin-tier-upgrade-requests/")[0].res({ data: upgrade });
  await flushPromises(); await flushPromises();
  return w;
};
const goTenants = async (w, tenants) => {
  await btn(w, "adminConsole.tenantLifecycleControls").trigger("click");
  await flushPromises();
  gets("/admin-tenants/").at(-1).res({
    data: { results: tenants, pagination: { page: 1, total: tenants.length, total_pages: 1, has_next: false, has_prev: false } },
  });
  await flushPromises(); await flushPromises();
};
const goMonitoring = async (w) => {
  await btn(w, "adminConsole.reservationFollowUpSla").trigger("click");
  await flushPromises();
};

describe("heavy52-a AdminConsole fetch sequence guards", () => {
  it("leads: slow earlier filter response does not overwrite the newer list", async () => {
    const w = track(shallowMount(AdminConsole, { global: { stubs } }));
    await flushPromises();
    gets("/admin-tier-upgrade-requests/")[0].res({ data: [] });
    // Change the status filter while the first leads fetch is in flight.
    const select = w.findAll("select").find((s) => s.html().includes("leadFilterActionable"));
    await select.setValue("all");
    await flushPromises();
    expect(gets("/leads/")).toHaveLength(2);
    gets("/leads/")[1].res({ data: [lead(2, "LeadNew")] });
    await flushPromises(); await flushPromises();
    gets("/leads/")[0].res({ data: [lead(1, "LeadOld")] });
    await flushPromises(); await flushPromises();
    expect(w.text()).toContain("LeadNew");
    expect(w.text()).not.toContain("LeadOld");
  });

  it("upgrade requests: slow earlier response does not overwrite the newer list", async () => {
    const w = track(shallowMount(AdminConsole, { global: { stubs } }));
    await flushPromises();
    gets("/leads/")[0].res({ data: [] });
    const select = w.findAll("select").find((s) => s.html().includes("upgradeFilterAll"));
    await select.setValue("all");
    await flushPromises();
    const req = (id, slug) => ({ id, tenant_slug: slug, status: "pending", current_plan_name: "A", target_plan_name: "B", payment_method: "cash", requested_at: "2026-12-01T00:00:00Z" });
    gets("/admin-tier-upgrade-requests/")[1].res({ data: [req(2, "upgrade-new")] });
    await flushPromises(); await flushPromises();
    gets("/admin-tier-upgrade-requests/")[0].res({ data: [req(1, "upgrade-old")] });
    await flushPromises(); await flushPromises();
    expect(w.text()).toContain("upgrade-new");
    expect(w.text()).not.toContain("upgrade-old");
  });

  it("audit logs: slow earlier refresh does not overwrite the newer page", async () => {
    const w = await mountConsole();
    await goMonitoring(w);
    gets("/admin-reservation-alerts/")[0].res({ data: { results: [], counts: {}, thresholds: {} } });
    gets("/provision-jobs/")[0].res({ data: [{ id: 9 }], headers: {} });
    await flushPromises();
    // Page-size change re-queries audit (watcher) while audit #1 is in flight.
    const sizeSelect = w.findAll("select").find((sel) => sel.html().includes(">25<"));
    await sizeSelect.setValue(25);
    await flushPromises();
    const entry = (id, action) => ({ id, action, actor_username: "admin", target_repr: "x", metadata: {}, created_at: "2026-12-01T00:00:00Z" });
    const page = (e) => ({ data: { results: [e], pagination: { page: 1, total: 1, total_pages: 1, has_next: false, has_prev: false } } });
    gets("/admin-audit-logs/")[1].res(page(entry(2, "AuditNew")));
    await flushPromises(); await flushPromises();
    gets("/admin-audit-logs/")[0].res(page(entry(1, "AuditOld")));
    await flushPromises(); await flushPromises();
    for (const b of btns(w, "adminConsole.show")) await b.trigger("click");
    await flushPromises();
    expect(w.text()).toContain("AuditNew");
    expect(w.text()).not.toContain("AuditOld");
  });

  it("reservation alerts: slow earlier state response does not overwrite the newer state", async () => {
    const w = await mountConsole();
    await goMonitoring(w);
    gets("/provision-jobs/")[0].res({ data: [], headers: {} });
    gets("/admin-audit-logs/")[0].res({ data: { results: [], pagination: { page: 1, total: 0, total_pages: 1 } } });
    await flushPromises();
    await btn(w, "adminConsole.overdueOnly").trigger("click");
    await flushPromises();
    const alert = (id, name) => ({ id, name, sla_state: "overdue", status: "pending", created_at: "2026-12-01T00:00:00Z" });
    const payload = (a) => ({ data: { results: [a], counts: { overdue: 1, total_alerts: 1 }, thresholds: {} } });
    // [0]=view fetch, [1]=panel-open watcher fetch, [2]=overdue-state fetch.
    expect(gets("/admin-reservation-alerts/")).toHaveLength(3);
    gets("/admin-reservation-alerts/")[2].res(payload(alert(2, "AlertNew")));
    await flushPromises(); await flushPromises();
    gets("/admin-reservation-alerts/")[0].res(payload(alert(1, "AlertOld")));
    gets("/admin-reservation-alerts/")[1].res(payload(alert(1, "AlertOld")));
    await flushPromises(); await flushPromises();
    expect(w.text()).toContain("AlertNew");
    expect(w.text()).not.toContain("AlertOld");
  });

  it("provision jobs: slow earlier response does not overwrite the newer list", async () => {
    const w = await mountConsole();
    await goMonitoring(w);
    gets("/admin-reservation-alerts/")[0].res({ data: { results: [], counts: {}, thresholds: {} } });
    gets("/admin-audit-logs/")[0].res({ data: { results: [], pagination: { page: 1, total: 0, total_pages: 1 } } });
    await flushPromises();
    w.findComponent({ name: "AdminConsoleProvisioningJobs" }).vm.$emit("refresh");
    await flushPromises();
    gets("/provision-jobs/")[1].res({ data: [{ id: 2 }], headers: {} });
    await flushPromises(); await flushPromises();
    gets("/provision-jobs/")[0].res({ data: [{ id: 1 }], headers: {} });
    await flushPromises(); await flushPromises();
    const jobsStub = w.findComponent({ name: "AdminConsoleProvisioningJobs" });
    expect(jobsStub.props("jobs").map((j) => j.id)).toEqual([2]);
  });

  it("plan feature flags: slow earlier response does not overwrite the newer rows", async () => {
    const w = await mountConsole();
    await btn(w, "adminConsole.planFeatureFlags").trigger("click");
    await flushPromises();
    await btn(w, "adminConsole.planFeatureFlags").trigger("click"); // not loaded yet: refetch
    await flushPromises();
    const rows = (key) => ({ data: { plans: [{ plan_code: "pro", plan_name: "Pro", plan_is_active: true, feature_flags: [{ key, label: key, enabled: true, config: null }] }] } });
    gets("/admin-plan-feature-flags/")[1].res(rows("flag-new"));
    await flushPromises(); await flushPromises();
    gets("/admin-plan-feature-flags/")[0].res(rows("flag-old"));
    await flushPromises(); await flushPromises();
    for (const b of btns(w, "adminConsole.show")) await b.trigger("click");
    await flushPromises();
    expect(w.text()).toContain("flag-new");
    expect(w.text()).not.toContain("flag-old");
  });
});

describe("heavy52-a AdminConsole modal switch guards + armed confirms", () => {
  it("live orders: slow tenant A response does not overwrite tenant B's modal", async () => {
    const w = await mountConsole();
    await goTenants(w, [tenant(1, "TenantA"), tenant(2, "TenantB")]);
    const liveBtns = btns(w, "adminConsole.liveOrders.button");
    await liveBtns[0].trigger("click");
    await liveBtns[1].trigger("click");
    await flushPromises();
    const modal = () => w.findComponent({ name: "AdminConsoleLiveOrdersModal" });
    gets("/live-orders/")[1].res({ data: { results: [{ id: 22, order_number: "B-ORD" }], active_order_count: 1 } });
    await flushPromises(); await flushPromises();
    gets("/live-orders/")[0].res({ data: { results: [{ id: 11, order_number: "A-ORD" }], active_order_count: 1 } });
    await flushPromises(); await flushPromises();
    expect(modal().props("tenant").id).toBe(2);
    expect(modal().props("orders").map((o) => o.order_number)).toEqual(["B-ORD"]);
    expect(modal().props("loading")).toBe(false);
  });

  it("delivery pricing: slow tenant A response does not overwrite tenant B's form", async () => {
    const w = await mountConsole();
    await goTenants(w, [tenant(1, "TenantA"), tenant(2, "TenantB")]);
    const delBtns = btns(w, "adminConsole.delivery.button");
    await delBtns[0].trigger("click");
    await delBtns[1].trigger("click");
    await flushPromises();
    const drawer = () => w.findComponent({ name: "AdminConsoleDeliveryPricingDrawer" });
    const payload = (fee) => ({ data: { delivery: { delivery_fee: fee, delivery_base_fee: 0, delivery_per_km: 0, delivery_free_over: 0, delivery_minimum_order: 0, delivery_radius_km: null, delivery_zone_description: "", delivery_commission_pct: 0, marketplace_commission_pct: 0, platform_delivery_enabled: false } } });
    gets("/delivery/")[1].res(payload(22));
    await flushPromises(); await flushPromises();
    gets("/delivery/")[0].res(payload(11));
    await flushPromises(); await flushPromises();
    expect(drawer().props("tenant").id).toBe(2);
    expect(drawer().props("form").delivery_fee).toBe(22);
    expect(drawer().props("loading")).toBe(false);
  });

  it("delivery pricing: opening another tenant is blocked while a save is in flight", async () => {
    const w = await mountConsole();
    await goTenants(w, [tenant(1, "TenantA"), tenant(2, "TenantB")]);
    const delBtns = btns(w, "adminConsole.delivery.button");
    await delBtns[0].trigger("click");
    await flushPromises();
    gets("/delivery/")[0].res({ data: { delivery: { delivery_fee: 11, delivery_base_fee: 0, delivery_per_km: 0, delivery_free_over: 0, delivery_minimum_order: 0, delivery_radius_km: null, delivery_zone_description: "", delivery_commission_pct: 0, marketplace_commission_pct: 0, platform_delivery_enabled: false } } });
    await flushPromises(); await flushPromises();
    const drawer = () => w.findComponent({ name: "AdminConsoleDeliveryPricingDrawer" });
    drawer().vm.$emit("submit");
    await flushPromises();
    expect(adminApi.patch).toHaveBeenCalledTimes(1);
    await btns(w, "adminConsole.delivery.button")[1].trigger("click");
    await flushPromises();
    // No second delivery GET: the switch is blocked until the save settles,
    // so the save completion cannot close tenant B's drawer.
    expect(gets("/delivery/")).toHaveLength(1);
    adminMutQ[0].res({ data: {} });
    await flushPromises(); await flushPromises();
    expect(drawer().props("open")).toBe(false);
    expect(drawer().props("tenant").id).toBe(1);
  });

  it("tenant lifecycle: suspend prompt is armed, double click opens one prompt, one PUT", async () => {
    const w = await mountConsole();
    await goTenants(w, [tenant(1, "TenantA")]);
    await btn(w, "adminConsole.suspend").trigger("click");
    await btn(w, "adminConsole.suspend").trigger("click");
    await flushPromises();
    expect(promptMock).toHaveBeenCalledTimes(1);
    promptQ[0].res("reason");
    await flushPromises();
    expect(adminApi.put).toHaveBeenCalledTimes(1);
    adminMutQ[0].res({ data: { detail: "ok" } });
    await flushPromises();
    gets("/admin-tenants/").at(-1).res({ data: { results: [tenant(1, "TenantA")], pagination: { page: 1, total: 1, total_pages: 1 } } });
    await flushPromises();
  });

  it("plan flag save: confirm is armed, double click opens one confirm, one PUT", async () => {
    const w = await mountConsole();
    await btn(w, "adminConsole.planFeatureFlags").trigger("click");
    await flushPromises();
    gets("/admin-plan-feature-flags/")[0].res({ data: { plans: [{ plan_code: "pro", plan_name: "Pro", plan_is_active: true, feature_flags: [{ key: "flag-a", label: "flag-a", enabled: true, config: null }] }] } });
    await flushPromises(); await flushPromises();
    for (const b of btns(w, "adminConsole.show")) await b.trigger("click");
    await flushPromises();
    await btn(w, "adminConsole.saveFlag").trigger("click");
    const again = btn(w, "adminConsole.saveFlag") || btn(w, "common.saving");
    if (again) await again.trigger("click");
    await flushPromises();
    expect(confirmMock).toHaveBeenCalledTimes(1);
    confirmQ[0].res(true);
    await flushPromises();
    expect(adminApi.put).toHaveBeenCalledTimes(1);
    adminMutQ[0].res({ data: {} });
    await flushPromises();
  });
});

// ── WaiterPage ──────────────────────────────────────────────────────────────
const item = (id) => ({ id, dish_name: `Dish${id}`, qty: 1, unit_price: "10.00", subtotal: "10.00", course: 2, is_ready: false });
const order = (id, slug, label) => ({
  id, order_number: `A${id}`, status: "pending", fulfillment_type: "table",
  table_label: label, table_slug: slug, currency: "MAD", total: "120.00",
  paid_total: "0.00", items: [item(id * 10 + 1)], fired_course: 1,
  created_at: new Date().toISOString(), status_updated_at: new Date().toISOString(),
});
const mountWaiter = async () => {
  // P0 truth: permissions fail closed; seed a waiter who may manage orders.
  useSessionStore().user = {
    id: 1, role: "tenant_staff",
    permissions: { manage_orders: true, view_revenue: true, edit_menu: true, kitchen: true },
  };
  waiterOrders = [order(1, "t5", "Table 5"), order(2, "t6", "Table 6")];
  waiterTables = [
    { id: 5, slug: "t5", status: "open", capacity: 4 },
    { id: 6, slug: "t6", status: "open", capacity: 4 },
  ];
  const w = track(shallowMount(WaiterPage, { global: { stubs } }));
  await flushPromises(); await flushPromises();
  return w;
};
const cards = (w) => {
  const named = w.findAllComponents({ name: "WaiterOrderCard" });
  if (named.length) return named;
  return w.findAllComponents({}).filter((c) => c.props && c.props("order"));
};

describe("heavy52-a WaiterPage void/comp + single-lock serialization", () => {
  it("void in flight blocks comp on the same item (and the comp sheet)", async () => {
    const w = await mountWaiter();
    cards(w)[0].vm.$emit("void-item", item(11));
    await flushPromises();
    await btn(w, "waiterPage.voidReasonWrongItem").trigger("click");
    await btn(w, "waiterPage.voidItem").trigger("click");
    await flushPromises();
    expect(api.post).toHaveBeenCalledTimes(1);
    expect(apiMutQ[0].url).toContain("/void/");
    cards(w)[0].vm.$emit("comp-item", item(11));
    await flushPromises();
    expect(btn(w, "waiterPage.compItem")).toBeUndefined();
    apiMutQ[0].res({ data: {} });
    await flushPromises(); await flushPromises();
    // Lock released: comp sheet opens now.
    cards(w)[0].vm.$emit("comp-item", item(11));
    await flushPromises();
    expect(btn(w, "waiterPage.compItem")).toBeTruthy();
  });

  it("comp in flight blocks void on the same item (and the void sheet)", async () => {
    const w = await mountWaiter();
    cards(w)[0].vm.$emit("comp-item", item(11));
    await flushPromises();
    await btn(w, "waiterPage.compReasonGoodwill").trigger("click");
    await btn(w, "waiterPage.compItem").trigger("click");
    await flushPromises();
    expect(api.post).toHaveBeenCalledTimes(1);
    expect(apiMutQ[0].url).toContain("/comp/");
    cards(w)[0].vm.$emit("void-item", item(11));
    await flushPromises();
    expect(btn(w, "waiterPage.voidItem")).toBeUndefined();
    apiMutQ[0].res({ data: {} });
    await flushPromises(); await flushPromises();
  });

  it("fireCourse serializes across orders on the single firing lock", async () => {
    const w = await mountWaiter();
    cards(w)[0].vm.$emit("fire-course");
    await flushPromises();
    cards(w)[1].vm.$emit("fire-course");
    await flushPromises();
    expect(api.post).toHaveBeenCalledTimes(1);
    apiMutQ[0].res({ data: { fired_course: 2 } });
    await flushPromises(); await flushPromises();
    cards(w)[1].vm.$emit("fire-course");
    await flushPromises();
    expect(api.post).toHaveBeenCalledTimes(2);
    apiMutQ[1].res({ data: { fired_course: 2 } });
    await flushPromises();
  });

  it("markTableStatus serializes across tables on the single marking lock", async () => {
    const w = await mountWaiter();
    const dirty = btns(w, "waiterPage.markDirty");
    expect(dirty.length).toBeGreaterThanOrEqual(2);
    await dirty[0].trigger("click");
    await btns(w, "waiterPage.markDirty")[1].trigger("click");
    await flushPromises();
    expect(api.patch).toHaveBeenCalledTimes(1);
    apiMutQ[0].res({ data: {} });
    await flushPromises(); await flushPromises();
    // First table is now dirty (its button is gone); second table is index 0.
    await btns(w, "waiterPage.markDirty")[0].trigger("click");
    await flushPromises();
    expect(api.patch).toHaveBeenCalledTimes(2);
    apiMutQ[1].res({ data: {} });
    await flushPromises();
  });

  it("markRefundHandedBack double-tap posts once", async () => {
    const w = await mountWaiter();
    cards(w)[0].vm.$emit("refund-handed-back");
    cards(w)[0].vm.$emit("refund-handed-back");
    await flushPromises();
    expect(api.post).toHaveBeenCalledTimes(1);
    apiMutQ[0].res({ data: { refund_due: "0.00", refund_due_by_method: {} } });
    await flushPromises(); await flushPromises();
    cards(w)[0].vm.$emit("refund-handed-back");
    await flushPromises();
    expect(api.post).toHaveBeenCalledTimes(2);
    apiMutQ[1].res({ data: { refund_due: "0.00", refund_due_by_method: {} } });
    await flushPromises();
  });
});
