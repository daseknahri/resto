// Heavy49-A UI (25 Dec 2026) — carried single-lock / fetch-stale residuals:
// ClosureDates delete lock was overwritten by a second row (two confirms /
// DELETEs, first finally re-enabled the second) and a slow initial fetch
// landing after an add wiped the added date; AdminDriverScaleBoard refresh
// started before an incident resolve resurrected it (stale error cleared the
// board); AdminFlashSales refresh overwrote a toggle, startEdit switched the
// form mid-submit (completion wiped the new edit) and toggle raced submit;
// OwnerStaffPage period fetch resurrected a removed member, permission
// toggles overwrote the single savingId across members, and remove /
// force-clock-out confirms were unarmed and cross-raced.
import { describe, expect, it, vi, beforeEach, afterEach } from "vitest";
import { mount, flushPromises } from "@vue/test-utils";
import { setActivePinia, createPinia } from "pinia";

const getD = [];
const postD = [];
const defer = (q) => new Promise((res, rej) => q.push({ res, rej }));
vi.mock("../../lib/api", () => ({
  extractApiErrorMessage: (err, fallback = "") => fallback,
  default: {
    get: vi.fn(() => defer(getD)),
    post: vi.fn(() => defer(postD)),
    patch: vi.fn(() => defer(postD)),
    put: vi.fn(() => defer(postD)),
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
const confirmD = [];
const confirmMock = vi.fn(() => defer(confirmD));
vi.mock("../../composables/useConfirmModal", () => ({
  useConfirmModal: () => ({ confirm: confirmMock }),
}));
vi.mock("../../composables/useFocusTrap", () => ({ useFocusTrap: () => {} }));
vi.mock("vue-router", () => ({ useRoute: () => ({ query: {} }) }));

import api from "../../lib/api";
import ClosureDates from "../../components/ClosureDates.vue";
import AdminDriverScaleBoard from "../../components/AdminDriverScaleBoard.vue";
import AdminFlashSales from "../../pages/AdminFlashSales.vue";
import OwnerStaffPage from "../../pages/OwnerStaffPage.vue";

const btnExact = (w, text) => w.findAll("button").find((b) => b.text().trim() === text);
const btnsExact = (w, text) => w.findAll("button").filter((b) => b.text().trim() === text);
let wrappers = [];
const track = (w) => { wrappers.push(w); return w; };
const stubs = {
  Teleport: { template: "<slot />" },
  Transition: { template: "<slot />" },
  AppIcon: { template: "<span />" },
};

beforeEach(() => {
  getD.length = 0; postD.length = 0; confirmD.length = 0;
  document.body.innerHTML = "";
  localStorage.clear();
  setActivePinia(createPinia());
  vi.clearAllMocks();
});
afterEach(() => { wrappers.forEach((w) => w.unmount()); wrappers = []; });

describe("heavy49-a ClosureDates delete lock + stale fetch", () => {
  it("second row delete cannot overwrite the first delete lock", async () => {
    const w = track(mount(ClosureDates, { global: { stubs } }));
    getD[0].res({ data: [
      { id: 1, date: "2099-01-01", label: "AlphaDay" },
      { id: 2, date: "2099-02-02", label: "BetaDay" },
    ] });
    await flushPromises();
    const removes = w.findAll('button[aria-label^="common.remove"]');
    await removes[0].trigger("click");
    await removes[1].trigger("click");
    expect(confirmMock).toHaveBeenCalledTimes(1);
    confirmD[0].res(true);
    await flushPromises();
    expect(api.delete).toHaveBeenCalledTimes(1);
    // Still blocked while the first DELETE is in flight.
    await w.findAll('button[aria-label^="common.remove"]')[1].trigger("click");
    expect(confirmMock).toHaveBeenCalledTimes(1);
    postD[0].res({ data: {} });
    await flushPromises();
    expect(w.text()).not.toContain("AlphaDay");
    expect(w.text()).toContain("BetaDay");
  });

  it("slow initial fetch landing after an add does not wipe the added date", async () => {
    const w = track(mount(ClosureDates, { global: { stubs } }));
    await w.get("#closure-date").setValue("2099-03-03");
    await w.get("#closure-label").setValue("GammaDay");
    await btnExact(w, "closureDates.add").trigger("click");
    postD[0].res({ data: { id: 3, date: "2099-03-03", label: "GammaDay" } });
    await flushPromises();
    expect(w.text()).toContain("GammaDay");
    getD[0].res({ data: [] });
    await flushPromises();
    expect(w.text()).toContain("GammaDay");
  });
});

describe("heavy49-a AdminDriverScaleBoard stale fetch", () => {
  const mountBoard = async () => {
    const w = track(mount(AdminDriverScaleBoard, { global: { stubs } }));
    getD[0].res({ data: { incidents: [{ id: 5, kind: "sos", status: "open", driver_id: 2, driver_name: "Youssef", message: "help" }] } });
    getD[1].res({ data: { shifts: [] } });
    await flushPromises();
    return w;
  };

  it("refresh started before a resolve does not resurrect the incident", async () => {
    const w = await mountBoard();
    await btnExact(w, "adminDrivers.refresh").trigger("click"); // getD 2,3 stale
    await btnExact(w, "adminDrivers.incidentResolve").trigger("click");
    postD[0].res({ data: {} });
    await flushPromises(); // run() refetch getD 4,5
    getD[4].res({ data: { incidents: [{ id: 5, kind: "sos", status: "resolved", driver_id: 2, driver_name: "Youssef" }] } });
    getD[5].res({ data: { shifts: [] } });
    await flushPromises();
    expect(w.text()).toContain("adminDrivers.incidentResolved");
    getD[2].res({ data: { incidents: [{ id: 5, kind: "sos", status: "open", driver_id: 2, driver_name: "Youssef" }] } });
    getD[3].res({ data: { shifts: [] } });
    await flushPromises();
    expect(w.text()).toContain("adminDrivers.incidentResolved");
    expect(btnExact(w, "adminDrivers.incidentResolve")).toBeUndefined();
  });

  it("stale refresh error does not clear the newer board", async () => {
    const w = await mountBoard();
    await btnExact(w, "adminDrivers.refresh").trigger("click"); // getD 2,3 stale
    await btnExact(w, "adminDrivers.incidentResolve").trigger("click");
    postD[0].res({ data: {} });
    await flushPromises();
    getD[4].res({ data: { incidents: [{ id: 5, kind: "sos", status: "resolved", driver_id: 2, driver_name: "Youssef" }] } });
    getD[5].res({ data: { shifts: [] } });
    await flushPromises();
    getD[2].rej(new Error("offline"));
    getD[3].res({ data: { shifts: [] } });
    await flushPromises();
    expect(w.text()).toContain("Youssef");
    expect(w.text()).toContain("adminDrivers.incidentResolved");
  });
});

describe("heavy49-a AdminFlashSales stale fetch + submit identity", () => {
  const sale = (id, name, is_active = true) => ({
    id, name, discount_value: 10, is_active, is_live: is_active,
    active_from: "2099-01-01T10:00:00Z", active_until: "2099-01-02T10:00:00Z",
    max_redemptions: null, redemption_count: 0, description: "",
  });
  const mountSales = async (rows) => {
    const w = track(mount(AdminFlashSales, { global: { stubs } }));
    getD[0].res({ data: rows });
    await flushPromises();
    return w;
  };

  it("refresh started before a toggle does not restore the old state", async () => {
    const w = await mountSales([sale(1, "AlphaSale")]);
    await btnExact(w, "adminFlashSales.refresh").trigger("click"); // getD[1] stale
    await btnExact(w, "adminFlashSales.pause").trigger("click");
    postD[0].res({ data: sale(1, "AlphaSale", false) });
    await flushPromises();
    expect(btnExact(w, "adminFlashSales.activate")).toBeTruthy();
    getD[1].res({ data: [sale(1, "AlphaSale", true)] });
    await flushPromises();
    expect(btnExact(w, "adminFlashSales.activate")).toBeTruthy();
    expect(btnExact(w, "adminFlashSales.pause")).toBeUndefined();
  });

  it("startEdit cannot switch the form while an edit submit is in flight", async () => {
    const w = await mountSales([sale(1, "AlphaSale"), sale(2, "BetaSale")]);
    const edits = btnsExact(w, "adminFlashSales.edit");
    await edits[0].trigger("click");
    expect(w.get("#flash-sale-name").element.value).toBe("AlphaSale");
    await btnExact(w, "adminFlashSales.editSave").trigger("click");
    await btnsExact(w, "adminFlashSales.edit")[1].trigger("click");
    expect(w.get("#flash-sale-name").element.value).toBe("AlphaSale");
    postD[0].res({ data: sale(1, "AlphaSale") });
    await flushPromises();
    expect(w.text()).toContain("BetaSale");
  });

  it("toggle cannot race an in-flight edit submit", async () => {
    const w = await mountSales([sale(1, "AlphaSale")]);
    await btnExact(w, "adminFlashSales.edit").trigger("click");
    await btnExact(w, "adminFlashSales.editSave").trigger("click");
    await btnExact(w, "adminFlashSales.pause").trigger("click");
    expect(api.patch).toHaveBeenCalledTimes(1);
    postD[0].res({ data: sale(1, "AlphaSale") });
    await flushPromises();
  });
});

describe("heavy49-a OwnerStaffPage stale fetch + action locks", () => {
  const member = (id, name, over = {}) => ({
    id, name, email: `${name.toLowerCase()}@example.com`, has_pin: true,
    permissions: { manage_orders: true, view_revenue: false, edit_menu: false, void_orders: true },
    stats: { orders_handled: 3, revenue: "90.00", last_active: null },
    shift: { is_clocked_in: false, clock_in: null },
    ...over,
  });
  const mountStaff = async (rows) => {
    const w = track(mount(OwnerStaffPage, { global: { stubs } }));
    getD[0].res({ data: { results: rows, stats_days: 7, currency: "MAD" } });
    await flushPromises();
    return w;
  };
  const expandAll = async (w) => {
    for (const b of btnsExact(w, "ownerStaff.manage")) await b.trigger("click");
    await flushPromises();
  };

  it("period fetch landing after a removal does not resurrect the member", async () => {
    const w = await mountStaff([member(1, "Sara"), member(2, "Omar")]);
    await expandAll(w);
    await btnExact(w, "ownerStaff.period30d").trigger("click"); // getD[1] stale
    await btnsExact(w, "ownerStaff.remove")[0].trigger("click");
    confirmD[0].res(true);
    await flushPromises();
    postD[0].res({ data: {} });
    await flushPromises();
    expect(w.text()).not.toContain("Sara");
    getD[1].res({ data: { results: [member(1, "Sara"), member(2, "Omar")], stats_days: 30, currency: "MAD" } });
    await flushPromises();
    expect(w.text()).not.toContain("Sara");
    expect(w.text()).toContain("Omar");
  });

  it("permission toggle for a second member cannot overwrite the saving lock", async () => {
    const w = await mountStaff([member(1, "Sara"), member(2, "Omar")]);
    await expandAll(w);
    const switches = w.findAll('button[role="switch"]');
    await switches[0].trigger("click"); // Sara manage_orders PATCH deferred
    const omarSwitch = w.findAll('button[role="switch"]')[5];
    await omarSwitch.trigger("click");
    expect(api.patch).toHaveBeenCalledTimes(1);
    expect(w.findAll('button[role="switch"]')[5].attributes("aria-checked")).toBe("true");
    postD[0].res({ data: {} });
    await flushPromises();
  });

  it("force clock-out cannot open a second confirm while remove confirm is pending", async () => {
    const w = await mountStaff([member(1, "Sara", { shift: { is_clocked_in: true, clock_in: "2099-01-01T08:00:00Z" } })]);
    await expandAll(w);
    await btnExact(w, "ownerStaff.remove").trigger("click");
    await btnExact(w, "ownerStaff.forceClockOut").trigger("click");
    expect(confirmMock).toHaveBeenCalledTimes(1);
    confirmD[0].res(false);
    await flushPromises();
    expect(api.delete).not.toHaveBeenCalled();
    expect(api.post).not.toHaveBeenCalled();
  });
});
