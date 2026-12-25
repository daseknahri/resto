// Heavy47-A UI (25 Dec 2026) — fresh stale-overwrite + action-lock gaps
// (not the heavy46 residuals):
// 1. GuestTableBill load() had no sequence guard: a slow load for table
//    A landed after the slug moved to B and showed A's bill under B
//    (pay amount from A, slug B); a 20s poll started before ask-bill
//    overwrote the fresh billing state with stale dining state; an
//    act() result for A landed after moving to B.
// 2. AdminBilling load() had no sequence guard: a slow filter/search
//    response overwrote the newer filter's ledger, and a slow
//    load-more append grafted old-filter rows + cursor onto the new
//    filter. Its six per-action locks also let record/void/heal/
//    reverse run concurrently across invoices (and same-invoice
//    combos the disabled matrix misses).
// 3. AdminDeliveryJobs fetchJobs() had no sequence guard (poll/filter/
//    page races; poll overwriting a just-acted job) and actingJobId
//    was overwritten by a second job action, whose buttons the first
//    action's finally then re-enabled mid-POST.
// 4. AdminRatingModeration actingId had the same overwrite (restore +
//    confirm-hide racing), and a load started before a successful
//    moderation resurrected the removed report.
import { describe, expect, it, vi, beforeEach, afterEach } from "vitest";
import { mount, shallowMount, flushPromises } from "@vue/test-utils";
import { setActivePinia, createPinia } from "pinia";
import { nextTick } from "vue";

const getD = [];
const postD = [];
const defer = (q) => new Promise((res, rej) => q.push({ res, rej }));
vi.mock("../../lib/api", () => ({
  extractApiErrorMessage: (err, fallback = "") => fallback,
  default: {
    get: vi.fn(() => defer(getD)),
    post: vi.fn(() => defer(postD)),
    patch: vi.fn(() => defer(postD)),
    delete: vi.fn(() => defer(postD)),
  },
}));
vi.mock("../../composables/useI18n", () => ({
  useI18n: () => ({
    t: (k, p) => (p ? `${k}(${JSON.stringify(p)})` : k),
    formatPrice: (n) => `${Number(n).toFixed(2)} MAD`,
    formatNumber: (v) => String(v),
    currentLocale: { value: "en" },
  }),
}));
const confirmMock = vi.fn(() => Promise.resolve(true));
const promptMock = vi.fn(() => Promise.resolve("reason text"));
vi.mock("../../composables/useConfirmModal", () => ({
  useConfirmModal: () => ({ confirm: confirmMock }),
}));
vi.mock("../../composables/usePromptModal", () => ({
  usePromptModal: () => ({ prompt: promptMock }),
}));

import api from "../../lib/api";
import GuestTableBill from "../../components/GuestTableBill.vue";
import AdminBilling from "../../pages/AdminBilling.vue";
import AdminDeliveryJobs from "../../pages/AdminDeliveryJobs.vue";
import AdminRatingModeration from "../../pages/AdminRatingModeration.vue";

const btnByText = (w, text) =>
  w.findAll("button").find((b) => b.text().includes(text));
const btnsByText = (w, text) =>
  w.findAll("button").filter((b) => b.text().includes(text));

let wrappers = [];
const track = (w) => { wrappers.push(w); return w; };

beforeEach(() => {
  getD.length = 0;
  postD.length = 0;
  document.body.innerHTML = "";
  localStorage.clear();
  setActivePinia(createPinia());
  vi.clearAllMocks();
  confirmMock.mockResolvedValue(true);
  promptMock.mockResolvedValue("reason text");
  api.get.mockImplementation(() => defer(getD));
  api.post.mockImplementation(() => defer(postD));
});
afterEach(() => {
  wrappers.forEach((w) => w.unmount());
  wrappers = [];
  vi.useRealTimers();
});

const guestPayload = (label, status = "dining") => ({
  table_label: label,
  status,
  own: { label: "Guest 1", seat: 0, signed: true },
  bill: { total: "50.00", balance: "50.00", own_share: "50.00" },
  rounds: [],
});

describe("heavy47-a GuestTableBill stale load/act", () => {
  it("slow load for the old table does not land under the new slug", async () => {
    const w = track(mount(GuestTableBill, { props: { tableSlug: "t7" } }));
    await w.setProps({ tableSlug: "t8" });
    expect(getD).toHaveLength(2);
    getD[1].res({ data: guestPayload("Table 8") });
    await flushPromises();
    expect(w.text()).toContain("Table 8");
    getD[0].res({ data: guestPayload("Table 7") });
    await flushPromises();
    expect(w.text()).toContain("Table 8");
    expect(w.text()).not.toContain("Table 7");
  });

  it("poll started before ask-bill does not overwrite billing state", async () => {
    vi.useFakeTimers();
    const w = track(mount(GuestTableBill, { props: { tableSlug: "t7" } }));
    getD[0].res({ data: guestPayload("Table 7", "dining") });
    await nextTick(); await nextTick();
    expect(w.text()).toContain("tableSession.state_dining");
    vi.advanceTimersByTime(20000); // poll load starts, stays in flight
    expect(getD).toHaveLength(2);
    await w.find('[data-testid="guest-ask-bill"]').trigger("click");
    expect(postD).toHaveLength(1);
    postD[0].res({ data: guestPayload("Table 7", "billing") });
    await nextTick(); await nextTick(); await nextTick();
    expect(w.text()).toContain("tableSession.state_billing");
    getD[1].res({ data: guestPayload("Table 7", "dining") });
    await nextTick(); await nextTick();
    expect(w.text()).toContain("tableSession.state_billing");
    expect(w.text()).not.toContain("tableSession.state_dining");
  });

  it("act result for the old table does not land under the new slug", async () => {
    const w = track(mount(GuestTableBill, { props: { tableSlug: "t7" } }));
    getD[0].res({ data: guestPayload("Table 7") });
    await flushPromises();
    await w.find('[data-testid="guest-ask-bill"]').trigger("click");
    expect(postD).toHaveLength(1);
    await w.setProps({ tableSlug: "t8" });
    getD[1].res({ data: guestPayload("Table 8") });
    await flushPromises();
    postD[0].res({ data: guestPayload("Table 7", "billing") });
    await flushPromises();
    expect(w.text()).toContain("Table 8");
    expect(w.text()).not.toContain("Table 7");
  });
});

const invoice = (overrides = {}) => ({
  id: 1, tenant_name: "Chez One", tenant_slug: "chez-one",
  period_start: "2026-12-01", period_end: "2027-01-01",
  due_date: "2026-12-01", plan_code: "basic", amount: "99.00",
  currency: "MAD", status: "due", recorded_by: null, paid_at: null,
  payment_method: "cash", ...overrides,
});
const billingPage = (rows, extra = {}) => ({
  data: { invoices: rows, total: rows.length, has_more: false, ...extra },
});

describe("heavy47-a AdminBilling stale load + action serialization", () => {
  it("slow initial load does not overwrite the newer filter ledger", async () => {
    const w = track(shallowMount(AdminBilling));
    await btnByText(w, "adminBilling.statusPaid").trigger("click");
    expect(getD).toHaveLength(2);
    getD[1].res(billingPage([invoice({ id: 2, tenant_name: "Paid Co", status: "paid" })]));
    await flushPromises();
    expect(w.text()).toContain("Paid Co");
    getD[0].res(billingPage([invoice({ id: 1, tenant_name: "Due Co" })]));
    await flushPromises();
    expect(w.text()).toContain("Paid Co");
    expect(w.text()).not.toContain("Due Co");
  });

  it("slow load-more append does not graft old-filter rows onto new filter", async () => {
    const w = track(shallowMount(AdminBilling));
    getD[0].res(billingPage([invoice({ id: 1, tenant_name: "Due Co" })],
      { total: 2, has_more: true, next_cursor: "cur1" }));
    await flushPromises();
    await btnByText(w, "adminBilling.loadMore").trigger("click");
    expect(getD).toHaveLength(2);
    await btnByText(w, "adminBilling.statusPaid").trigger("click");
    expect(getD).toHaveLength(3);
    getD[2].res(billingPage([invoice({ id: 3, tenant_name: "Paid Co", status: "paid" })]));
    await flushPromises();
    getD[1].res(billingPage([invoice({ id: 2, tenant_name: "Appended Co" })],
      { total: 2, has_more: true, next_cursor: "cur2" }));
    await flushPromises();
    expect(w.text()).toContain("Paid Co");
    expect(w.text()).not.toContain("Appended Co");
    expect(w.text()).not.toContain("Due Co");
    expect(btnByText(w, "adminBilling.loadMore")).toBeUndefined();
  });

  it("record and void serialize across invoices, then run again after settle", async () => {
    const w = track(shallowMount(AdminBilling));
    getD[0].res(billingPage([
      invoice({ id: 1, tenant_name: "Chez One" }),
      invoice({ id: 2, tenant_name: "Chez Two", tenant_slug: "chez-two" }),
    ]));
    await flushPromises();
    await btnsByText(w, "adminBilling.recordPayment")[0].trigger("click");
    await flushPromises();
    expect(postD).toHaveLength(1);
    // Void on the other invoice while record is in flight: no 2nd POST.
    await btnsByText(w, "adminBilling.voidInvoice")[1].trigger("click");
    await flushPromises();
    expect(postD).toHaveLength(1);
    postD[0].res({ data: {} });
    await flushPromises();
    // Record's reload.
    expect(getD).toHaveLength(2);
    getD[1].res(billingPage([
      invoice({ id: 1, tenant_name: "Chez One", status: "paid" }),
      invoice({ id: 2, tenant_name: "Chez Two", tenant_slug: "chez-two" }),
    ]));
    await flushPromises();
    await btnByText(w, "adminBilling.voidInvoice").trigger("click");
    await flushPromises();
    expect(postD).toHaveLength(2);
    postD[1].res({ data: {} });
    await flushPromises();
    getD[2].res(billingPage([]));
    await flushPromises();
  });
});

const job = (overrides = {}) => ({
  id: 11, order_number: "1101", tenant_id: 3, tenant_name: "Pizza Palace",
  driver: { id: 7, name: "Mohamed Driver", phone: "0622334455" },
  business_type: "restaurant", status: "failed", driver_payout: "18.50",
  created_at: "2026-02-01T10:25:00Z", ...overrides,
});

describe("heavy47-a AdminDeliveryJobs stale fetch + action serialization", () => {
  it("slow initial fetch does not overwrite the newer filter board", async () => {
    const w = track(shallowMount(AdminDeliveryJobs));
    // Mount: fetchJobs + fetchTenants.
    expect(getD).toHaveLength(2);
    const chip = w.findAll("button").find(
      (b) => b.text().includes("adminDeliveryJobs.statusFailed"));
    await chip.trigger("click");
    expect(getD).toHaveLength(3);
    getD[2].res({ data: { results: [job({ id: 22, order_number: "2202" })], total: 1 } });
    await flushPromises();
    expect(w.text()).toContain("2202");
    getD[0].res({ data: { results: [job({ id: 11, order_number: "1101", status: "delivered" })], total: 1 } });
    getD[1].res({ data: { results: [] } });
    await flushPromises();
    expect(w.text()).toContain("2202");
    expect(w.text()).not.toContain("1101");
  });

  it("redispatch serializes across jobs (lock not overwritten/cross-cleared)", async () => {
    const w = track(shallowMount(AdminDeliveryJobs));
    getD[0].res({ data: { results: [
      job({ id: 11, order_number: "1101" }),
      job({ id: 22, order_number: "2202" }),
    ], total: 2 } });
    getD[1].res({ data: { results: [] } });
    await flushPromises();
    // Expand job 11 (desktop + mobile detail buttons), redispatch it.
    await btnsByText(w, "adminDeliveryJobs.details")[0].trigger("click");
    await flushPromises();
    await btnsByText(w, "adminDeliveryJobs.redispatch")[0].trigger("click");
    await flushPromises();
    expect(postD).toHaveLength(1);
    // Expand job 22 and try to redispatch while 11 is in flight.
    await btnsByText(w, "adminDeliveryJobs.details")[1].trigger("click");
    await flushPromises();
    const redis = btnsByText(w, "adminDeliveryJobs.redispatch");
    expect(redis.length).toBeGreaterThan(0);
    await redis[0].trigger("click");
    await flushPromises();
    expect(postD).toHaveLength(1);
    postD[0].res({ data: { job: job({ id: 11, order_number: "1101", status: "searching" }) } });
    await flushPromises();
    // After settle the second job can be redispatched.
    await btnsByText(w, "adminDeliveryJobs.redispatch")[0].trigger("click");
    await flushPromises();
    expect(postD).toHaveLength(2);
    postD[1].res({ data: { job: job({ id: 22, order_number: "2202", status: "searching" }) } });
    await flushPromises();
  });
});

const report = (overrides = {}) => ({
  id: 1, tenant_name: "Chez One", tenant_slug: "chez-one", score: 1,
  reason: "spam", order_number: "501", comment: "bad",
  reported_by: "a@example.com", created_at: "2026-02-01T10:25:00Z",
  ...overrides,
});

describe("heavy47-a AdminRatingModeration serialization + stale load", () => {
  it("restore serializes against confirm-hide on another report", async () => {
    const w = track(shallowMount(AdminRatingModeration));
    getD[0].res({ data: { results: [
      report({ id: 1 }), report({ id: 2, tenant_name: "Chez Two", order_number: "502" }),
    ] } });
    await flushPromises();
    await w.findAll('[data-testid="admin-rating-restore"]')[0].trigger("click");
    await flushPromises();
    expect(postD).toHaveLength(1);
    await w.findAll('[data-testid="admin-rating-hide"]')[1].trigger("click");
    await flushPromises();
    expect(postD).toHaveLength(1);
    postD[0].res({ data: {} });
    await flushPromises();
    expect(w.text()).not.toContain("Chez One");
    await w.find('[data-testid="admin-rating-hide"]').trigger("click");
    await flushPromises();
    expect(postD).toHaveLength(2);
    postD[1].res({ data: {} });
    await flushPromises();
  });

  it("load started before a successful moderation does not resurrect it", async () => {
    const w = track(shallowMount(AdminRatingModeration));
    getD[0].res({ data: { results: [
      report({ id: 1 }), report({ id: 2, tenant_name: "Chez Two", order_number: "502" }),
    ] } });
    await flushPromises();
    // Restore #1 fails -> catch fires an (unawaited) reload, left in flight.
    await w.findAll('[data-testid="admin-rating-restore"]')[0].trigger("click");
    await flushPromises();
    postD[0].rej(new Error("boom"));
    await flushPromises();
    expect(getD).toHaveLength(2);
    // Restore #2 succeeds and removes it.
    await w.findAll('[data-testid="admin-rating-restore"]')[1].trigger("click");
    await flushPromises();
    expect(postD).toHaveLength(2);
    postD[1].res({ data: {} });
    await flushPromises();
    expect(w.text()).not.toContain("Chez Two");
    // The stale reload lands with both reports: #2 stays removed.
    getD[1].res({ data: { results: [
      report({ id: 1 }), report({ id: 2, tenant_name: "Chez Two", order_number: "502" }),
    ] } });
    await flushPromises();
    expect(w.text()).toContain("Chez One");
    expect(w.text()).not.toContain("Chez Two");
  });
});
