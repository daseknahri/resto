// Heavy48-A UI (25 Dec 2026) — fresh stale-overwrite + identity gaps
// (not the carried residuals): AdminCustomers list/detail/orders loads
// had no sequence or identity guard (slow customer A detail landed
// under selected B; a credit confirmed for A posted to B after a
// switch during the confirm), AdminRides fetch raced poll/filter and
// a pre-resolve poll resurrected a force-resolved ride,
// ChargeApprovalWatcher 5s poll resurrected an approved charge and
// repopulated after sign-out, DriverAssignPicker load raced
// close/reopen and kept the previous job's candidates/selection when
// the parent switched URLs.
import { describe, expect, it, vi, beforeEach, afterEach } from "vitest";
import { mount, flushPromises } from "@vue/test-utils";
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
vi.mock("../../lib/adminApi", () => ({
  default: {
    get: vi.fn(() => Promise.resolve({ data: {} })),
    patch: vi.fn(() => defer(postD)),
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
vi.mock("../../composables/useConfirmModal", () => ({
  useConfirmModal: () => ({ confirm: confirmMock }),
}));
vi.mock("../../composables/useFocusTrap", () => ({
  useFocusTrap: () => {},
}));
vi.mock("vue-router", () => ({
  useRoute: () => ({ query: {} }),
}));

import api from "../../lib/api";
import AdminCustomers from "../../pages/AdminCustomers.vue";
import AdminRides from "../../pages/AdminRides.vue";
import ChargeApprovalWatcher from "../../components/ChargeApprovalWatcher.vue";
import DriverAssignPicker from "../../components/DriverAssignPicker.vue";
import { useCustomerStore } from "../../stores/customer";

const btnExact = (w, text) =>
  w.findAll("button").find((b) => b.text().trim() === text);
const btnsExact = (w, text) =>
  w.findAll("button").filter((b) => b.text().trim() === text);

let wrappers = [];
const track = (w) => { wrappers.push(w); return w; };
const stubs = {
  Teleport: { template: "<slot />" },
  Transition: { template: "<slot />" },
  AppIcon: { template: "<span />" },
  CustomerAuthModal: { template: "<div />" },
};

beforeEach(() => {
  getD.length = 0;
  postD.length = 0;
  document.body.innerHTML = "";
  localStorage.clear();
  setActivePinia(createPinia());
  vi.clearAllMocks();
  confirmMock.mockResolvedValue(true);
  api.get.mockImplementation(() => defer(getD));
  api.post.mockImplementation(() => defer(postD));
  api.patch.mockImplementation(() => defer(postD));
});
afterEach(() => {
  wrappers.forEach((w) => w.unmount());
  wrappers = [];
  vi.useRealTimers();
});

const custRow = (id, name) => ({
  id, name, phone: "0611223344", phone_verified: true,
  email: `${name}@example.com`, wallet_balance: "10.00",
  loyalty_points: id * 100, is_driver: false, is_suspended: false,
  created_at: "2026-08-20T12:00:00Z",
});
const custDetail = (id, name, loyalty) => ({
  ...custRow(id, name), loyalty_points: loyalty, delivery_jobs: 0,
  trust: { avg_score: null, count: 0 },
  transactions: [], transactions_total: 0,
});

async function mountCustomers(rows) {
  const w = track(mount(AdminCustomers, { global: { stubs } }));
  getD[0].res({ data: { results: rows, total: rows.length } });
  await flushPromises();
  return w;
}

describe("heavy48-a AdminCustomers stale loads + credit identity", () => {
  it("slow list fetch does not overwrite the newer filter result", async () => {
    const w = await mountCustomers([custRow(1, "Alpha")]);
    const boxes = w.findAll('input[type="checkbox"]');
    await boxes[0].setValue(true); // verified filter fetch
    await boxes[1].setValue(true); // drivers filter fetch
    expect(getD).toHaveLength(3);
    getD[2].res({ data: { results: [custRow(2, "Bravo")], total: 1 } });
    await flushPromises();
    expect(w.text()).toContain("Bravo");
    getD[1].res({ data: { results: [custRow(1, "Alpha")], total: 1 } });
    await flushPromises();
    expect(w.text()).toContain("Bravo");
    expect(w.text()).not.toContain("Alpha");
  });

  it("slow detail for customer A does not land under selected B", async () => {
    const w = await mountCustomers([custRow(1, "Alpha"), custRow(2, "Bravo")]);
    const rows = w.findAll("tbody tr");
    await rows[0].trigger("click"); // open A, detail in flight
    await rows[1].trigger("click"); // open B before A lands
    expect(getD).toHaveLength(3);
    getD[2].res({ data: custDetail(2, "Bravo", 2222) });
    await flushPromises(); // B detail + B orders fetch starts
    expect(w.text()).toContain("2222");
    getD[1].res({ data: custDetail(1, "Alpha", 1111) });
    await flushPromises();
    expect(w.text()).toContain("2222");
    expect(w.text()).not.toContain("1111");
  });

  it("credit confirmed for A does not post to B after a switch", async () => {
    const w = await mountCustomers([custRow(1, "Alpha"), custRow(2, "Bravo")]);
    const rows = w.findAll("tbody tr");
    await rows[0].trigger("click");
    getD[1].res({ data: custDetail(1, "Alpha", 1111) });
    await flushPromises(); // orders fetch getD[2] left in flight
    const amount = w.find('input[type="number"]');
    await amount.setValue("50");
    let resolveConfirm;
    confirmMock.mockImplementationOnce(
      () => new Promise((res) => { resolveConfirm = res; }));
    await btnExact(w, "adminCustomers.creditBtn").trigger("click");
    expect(resolveConfirm).toBeTypeOf("function");
    await rows[1].trigger("click"); // switch to B during confirm
    const detailB = getD[getD.length - 1];
    detailB.res({ data: custDetail(2, "Bravo", 2222) });
    await flushPromises();
    resolveConfirm(true);
    await flushPromises();
    expect(api.post).not.toHaveBeenCalled();
  });
});

const ride = (id, rider, status = "searching") => ({
  id, rider: { id: id + 100, name: rider }, driver: null,
  pickup_label: "Pickup", dropoff_label: "Dropoff",
  fare: "30.00", status, paid_with_wallet: false,
  created_at: "2026-12-25T10:00:00Z",
});

async function mountRides(rides) {
  const w = track(mount(AdminRides, { global: { stubs } }));
  getD[0].res({ data: { results: rides, total: rides.length } });
  await flushPromises();
  return w;
}

describe("heavy48-a AdminRides stale fetch + resolve", () => {
  it("slow filter fetch does not overwrite the newer filter board", async () => {
    const w = await mountRides([ride(1, "RiderOne")]);
    await btnExact(w, "adminRides.statusCompleted").trigger("click");
    await btnExact(w, "adminRides.filterAll").trigger("click");
    expect(getD).toHaveLength(3);
    getD[2].res({ data: { results: [ride(2, "RiderTwo")], total: 1 } });
    await flushPromises();
    expect(w.text()).toContain("RiderTwo");
    getD[1].res({ data: { results: [ride(1, "RiderOne", "completed")], total: 1 } });
    await flushPromises();
    expect(w.text()).toContain("RiderTwo");
    expect(w.text()).not.toContain("RiderOne");
  });

  it("poll started before force-resolve does not resurrect the ride", async () => {
    vi.useFakeTimers();
    const w = track(mount(AdminRides, { global: { stubs } }));
    getD[0].res({ data: { results: [ride(1, "RiderOne")], total: 1 } });
    await nextTick(); await nextTick(); await nextTick();
    expect(w.text()).toContain("adminRides.statusSearching");
    vi.advanceTimersByTime(20000); // poll fetch in flight
    expect(getD).toHaveLength(2);
    await btnsExact(w, "adminRides.resolve")[0].trigger("click");
    const reason = w.findAll("input").find(
      (i) => i.attributes("placeholder") === undefined && i.element.type === "text");
    await reason.setValue("rider unreachable");
    await btnsExact(w, "adminRides.resolveConfirm")[0].trigger("click");
    await nextTick(); await nextTick();
    expect(postD).toHaveLength(1);
    postD[0].res({ data: {} });
    await nextTick(); await nextTick(); await nextTick();
    expect(w.text()).toContain("adminRides.statusCancelled");
    getD[1].res({ data: { results: [ride(1, "RiderOne")], total: 1 } });
    await nextTick(); await nextTick();
    expect(w.text()).toContain("adminRides.statusCancelled");
    // statusSearching still appears once as a filter chip; the ride
    // row itself must not be back to searching.
    expect(w.text().split("adminRides.statusSearching")).toHaveLength(2);
  });

  it("resolve panel cannot switch rides while a resolve is saving", async () => {
    const w = await mountRides([ride(1, "RiderOne"), ride(2, "RiderTwo")]);
    await btnsExact(w, "adminRides.resolve")[0].trigger("click");
    const reason = w.findAll("input").find(
      (i) => i.element.type === "text" && i.element.closest("td,div"));
    await reason.setValue("rider unreachable");
    await btnsExact(w, "adminRides.resolveConfirm")[0].trigger("click");
    await nextTick(); await nextTick();
    expect(postD).toHaveLength(1);
    // Second ride's resolve button (desktop row 2) while saving.
    const resolveBtns = btnsExact(w, "adminRides.resolve");
    await resolveBtns[resolveBtns.length - 1].trigger("click");
    await nextTick();
    expect(w.text()).not.toContain('adminRides.resolveTitle({"id":2})');
    expect(postD).toHaveLength(1);
    postD[0].res({ data: {} });
    await flushPromises();
  });
});

const charge = { id: 7, amount: "80.00", restaurant_name: "Resto Seven", order_number: "A7" };

describe("heavy48-a ChargeApprovalWatcher stale poll", () => {
  it("poll started before approve does not resurrect the charge", async () => {
    vi.useFakeTimers();
    useCustomerStore().setCustomer({ id: 1, wallet_balance: "200.00" });
    const w = track(mount(ChargeApprovalWatcher, { global: { stubs } }));
    getD[0].res({ data: { requests: [charge] } });
    await nextTick(); await nextTick();
    expect(w.text()).toContain("Resto Seven");
    vi.advanceTimersByTime(5000); // poll in flight
    expect(getD).toHaveLength(2);
    await btnExact(w, "chargeRequest.approve").trigger("click");
    expect(postD).toHaveLength(1);
    postD[0].res({ data: { new_balance: "120.00" } });
    await nextTick(); await nextTick(); await nextTick();
    expect(w.text()).not.toContain("Resto Seven");
    getD[1].res({ data: { requests: [charge] } });
    await nextTick(); await nextTick();
    expect(w.text()).not.toContain("Resto Seven");
  });

  it("fetch landing after sign-out does not repopulate charges", async () => {
    const store = useCustomerStore();
    store.setCustomer({ id: 1, wallet_balance: "200.00" });
    const w = track(mount(ChargeApprovalWatcher, { global: { stubs } }));
    expect(getD).toHaveLength(1);
    store.setCustomer(null);
    await nextTick();
    getD[0].res({ data: { requests: [charge] } });
    await flushPromises();
    expect(w.text()).not.toContain("Resto Seven");
  });
});

describe("heavy48-a DriverAssignPicker stale load + job switch", () => {
  const pickerProps = {
    loadUrl: "/admin/jobs/5/candidates/",
    assignUrl: "/admin/jobs/5/assign/",
    assignBody: { action: "assign" },
    fmtMoney: (v) => `${v} MAD`,
  };
  const cand = (id, name) => ({ id, name, approved: true, is_online: true, avg_rating: 4.9 });

  it("slow first load does not overwrite the reopened load", async () => {
    const w = track(mount(DriverAssignPicker, { props: pickerProps }));
    await btnExact(w, "driverAssign.assignCta").trigger("click"); // open, load 1
    await btnExact(w, "driverAssign.assignCta").trigger("click"); // close
    await btnExact(w, "driverAssign.assignCta").trigger("click"); // reopen, load 2
    expect(getD).toHaveLength(2);
    getD[1].res({ data: { results: [cand(9, "NewDriver")] } });
    await flushPromises();
    expect(w.text()).toContain("NewDriver");
    getD[0].res({ data: { results: [cand(8, "OldDriver")] } });
    await flushPromises();
    expect(w.text()).toContain("NewDriver");
    expect(w.text()).not.toContain("OldDriver");
  });

  it("switching job URLs resets candidates and selection", async () => {
    const w = track(mount(DriverAssignPicker, { props: pickerProps }));
    await btnExact(w, "driverAssign.assignCta").trigger("click");
    getD[0].res({ data: { results: [cand(9, "JobFiveDriver")] } });
    await flushPromises();
    const candBtn = w.findAll("button").find((b) => b.text().includes("JobFiveDriver"));
    await candBtn.trigger("click");
    expect(w.text()).toContain("driverAssign.confirmCta");
    await w.setProps({
      loadUrl: "/admin/jobs/6/candidates/",
      assignUrl: "/admin/jobs/6/assign/",
    });
    await flushPromises();
    expect(w.text()).not.toContain("JobFiveDriver");
    expect(w.text()).not.toContain("driverAssign.confirmCta");
  });
});
