// Heavy50-A UI (25 Dec 2026) — carried single-lock residuals:
// OwnerTables toggle/delete overwrote the single togglingId/deletingId
// across rows (delete confirm unarmed, bulk-generate confirm unarmed so a
// double click fired two confirms + two bulk POSTs, rename could be
// switched/raced mid-PUT) and a slow refresh landing after a delete
// resurrected the table; AdminDeliveryZones delete confirm was unarmed
// and unserialized, openEdit/openCreate switched the form mid-save (the
// completion wrote the saved zone into the newly opened row and closed
// its form), and a slow initial fetch wiped a just-created zone;
// OwnerFloorSections edit switched mid-save (completion wiped the new
// edit), removeSection had no busy guard (second row delete raced the
// first), and a slow initial fetch wiped a just-created section.
import { describe, expect, it, vi, beforeEach, afterEach } from "vitest";
import { mount, flushPromises } from "@vue/test-utils";
import { setActivePinia, createPinia } from "pinia";

const getD = [];
const mutD = [];
const defer = (q) => new Promise((res, rej) => q.push({ res, rej }));
vi.mock("../../lib/api", () => ({
  extractApiErrorMessage: (err, fallback = "") => fallback,
  default: {
    get: vi.fn(() => defer(getD)),
    post: vi.fn(() => defer(mutD)),
    patch: vi.fn(() => defer(mutD)),
    put: vi.fn(() => defer(mutD)),
    delete: vi.fn(() => defer(mutD)),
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
vi.mock("qrcode", () => ({
  default: { toDataURL: vi.fn().mockResolvedValue("data:image/png;base64,AAAA") },
}));

import api from "../../lib/api";
import OwnerTables from "../../pages/OwnerTables.vue";
import AdminDeliveryZones from "../../pages/AdminDeliveryZones.vue";
import OwnerFloorSections from "../../components/OwnerFloorSections.vue";

const btnExact = (w, text) => w.findAll("button").find((b) => b.text().trim() === text);
const btnsExact = (w, text) => w.findAll("button").filter((b) => b.text().trim() === text);
const btnLabel = (w, label) => w.findAll("button").find((b) => b.attributes("aria-label") === label);
let wrappers = [];
const track = (w) => { wrappers.push(w); return w; };
const stubs = {
  Teleport: { template: "<slot />" },
  Transition: { template: "<slot />" },
  AppIcon: { template: "<span />" },
  OwnerFloorSections: { template: "<div />" },
};

beforeEach(() => {
  getD.length = 0; mutD.length = 0; confirmD.length = 0;
  document.body.innerHTML = "";
  localStorage.clear();
  setActivePinia(createPinia());
  vi.clearAllMocks();
});
afterEach(() => { wrappers.forEach((w) => w.unmount()); wrappers = []; });

const table = (id, label) => ({ id, label, slug: `t-${id}`, is_active: true, position: id, open_orders: 0 });
const mountTables = async () => {
  const w = track(mount(OwnerTables, { global: { stubs } }));
  getD[0].res({ data: [table(1, "AlphaTable"), table(2, "BetaTable")] });
  await flushPromises(); await flushPromises();
  return w;
};

describe("heavy50-a OwnerTables single-lock + stale fetch", () => {
  it("toggle serializes across rows and blocks delete while in flight", async () => {
    const w = await mountTables();
    await btnsExact(w, "ownerTables.disable")[0].trigger("click"); // Alpha PUT pending
    expect(api.put).toHaveBeenCalledTimes(1);
    await btnsExact(w, "ownerTables.disable").at(-1).trigger("click"); // Beta toggle
    await btnsExact(w, "ownerTables.delete").at(-1).trigger("click"); // Beta delete
    expect(api.put).toHaveBeenCalledTimes(1);
    expect(confirmMock).toHaveBeenCalledTimes(0);
    mutD[0].res({ data: {} });
    await flushPromises();
    // Lock released: Beta toggle now works.
    await btnsExact(w, "ownerTables.disable").at(-1).trigger("click");
    expect(api.put).toHaveBeenCalledTimes(2);
    mutD[1].res({ data: {} });
    await flushPromises();
  });

  it("delete confirm is armed: second delete/toggle cannot race it", async () => {
    const w = await mountTables();
    await btnsExact(w, "ownerTables.delete")[0].trigger("click"); // Alpha confirm pending
    await btnsExact(w, "ownerTables.delete").at(-1).trigger("click"); // Beta delete
    await btnsExact(w, "ownerTables.disable").at(-1).trigger("click"); // Beta toggle
    expect(confirmMock).toHaveBeenCalledTimes(1);
    expect(api.put).toHaveBeenCalledTimes(0);
    confirmD[0].res(true);
    await flushPromises(); // DELETE pending
    expect(api.delete).toHaveBeenCalledTimes(1);
    await btnsExact(w, "ownerTables.disable")[0].trigger("click");
    expect(api.put).toHaveBeenCalledTimes(0);
    mutD[0].res({ data: {} });
    await flushPromises();
    expect(w.text()).not.toContain("AlphaTable");
    expect(w.text()).toContain("BetaTable");
  });

  it("slow refresh landing after a delete does not resurrect the table", async () => {
    const w = await mountTables();
    // Age the cache entry so refresh revalidates in background (grid stays).
    for (let i = 0; i < localStorage.length; i++) {
      const k = localStorage.key(i);
      if (k && k.includes("owner.tables")) {
        const entry = JSON.parse(localStorage.getItem(k));
        entry.ts -= 10 * 60 * 1000;
        localStorage.setItem(k, JSON.stringify(entry));
      }
    }
    await btnExact(w, "common.refresh").trigger("click"); // getD[1] stale
    await flushPromises();
    await btnsExact(w, "ownerTables.delete")[0].trigger("click");
    confirmD[0].res(true);
    await flushPromises();
    mutD[0].res({ data: {} });
    await flushPromises();
    expect(w.text()).not.toContain("AlphaTable");
    getD[1].res({ data: [table(1, "AlphaTable"), table(2, "BetaTable")] });
    await flushPromises(); await flushPromises();
    expect(w.text()).not.toContain("AlphaTable");
    expect(w.text()).toContain("BetaTable");
  });

  it("bulk generate confirm is armed: double click fires one confirm + one POST", async () => {
    const w = await mountTables();
    await btnExact(w, "ownerTables.create").trigger("click");
    await btnExact(w, "ownerTables.bulkGenerate").trigger("click");
    await btnExact(w, "ownerTables.generate").trigger("click");
    // Armed before the confirm: button already shows generating + disabled.
    await btnExact(w, "ownerTables.generating").trigger("click");
    expect(confirmMock).toHaveBeenCalledTimes(1);
    confirmD[0].res(true);
    await flushPromises(); // bulk POST pending
    expect(api.post).toHaveBeenCalledTimes(1);
    await btnExact(w, "ownerTables.generating").trigger("click");
    expect(confirmMock).toHaveBeenCalledTimes(1);
    mutD[0].res({ data: { detail: "ok" } });
    await flushPromises(); // fetchTables GET pending
    getD.at(-1).res({ data: [table(1, "AlphaTable"), table(2, "BetaTable")] });
    await flushPromises(); await flushPromises();
    expect(api.post).toHaveBeenCalledTimes(1);
  });

  it("rename cannot be switched or raced mid-PUT", async () => {
    const w = await mountTables();
    await btnsExact(w, "ownerTables.rename")[0].trigger("click"); // Alpha rename dialog
    const input = w.find('input[placeholder="ownerTables.tableLabelPlaceholder"]');
    await input.setValue("AlphaRenamed");
    await btnExact(w, "common.save").trigger("click"); // PUT pending
    expect(api.put).toHaveBeenCalledTimes(1);
    await btnsExact(w, "ownerTables.disable").at(-1).trigger("click"); // Beta toggle
    await btnsExact(w, "ownerTables.delete").at(-1).trigger("click"); // Beta delete
    await btnExact(w, "ownerTables.create").trigger("click"); // switch to create
    expect(api.put).toHaveBeenCalledTimes(1);
    expect(confirmMock).toHaveBeenCalledTimes(0);
    expect(w.text()).toContain("ownerTables.renameTable");
    expect(w.find('input[placeholder="ownerTables.tableLabelPlaceholder"]').element.value).toBe("AlphaRenamed");
    mutD[0].res({ data: {} });
    await flushPromises();
    expect(w.text()).toContain("AlphaRenamed");
    expect(w.text()).toContain("BetaTable");
  });
});

const zone = (id, name) => ({
  id, name, city: "Casablanca", center_lat: 33.57, center_lng: -7.59,
  approx_radius_km: 5, is_active: true, shape_type: "polygon",
  polygon: [{ lat: 33.57, lng: -7.58 }, { lat: 33.58, lng: -7.59 }, { lat: 33.56, lng: -7.6 }],
  fee_tiers: [],
});
const mountZones = async () => {
  const w = track(mount(AdminDeliveryZones, { global: { stubs } }));
  getD[0].res({ data: [zone(1, "AlphaZone"), zone(2, "BetaZone")] });
  await flushPromises();
  return w;
};

describe("heavy50-a AdminDeliveryZones single-lock + stale fetch", () => {
  it("delete confirm is armed and serializes across rows", async () => {
    const w = await mountZones();
    await btnLabel(w, "adminZones.delete AlphaZone").trigger("click");
    await btnLabel(w, "adminZones.delete BetaZone").trigger("click");
    expect(confirmMock).toHaveBeenCalledTimes(1);
    confirmD[0].res(true);
    await flushPromises(); // DELETE pending
    expect(api.delete).toHaveBeenCalledTimes(1);
    await btnLabel(w, "adminZones.delete BetaZone").trigger("click");
    expect(confirmMock).toHaveBeenCalledTimes(1);
    mutD[0].res({ data: {} });
    await flushPromises();
    expect(w.text()).not.toContain("AlphaZone");
    expect(w.text()).toContain("BetaZone");
  });

  it("openEdit/openCreate/delete cannot switch or race a save in flight", async () => {
    const w = await mountZones();
    await btnLabel(w, "adminZones.edit AlphaZone").trigger("click");
    await w.get("#az-name").setValue("AlphaRenamed");
    await btnExact(w, "adminZones.saveBtn").trigger("click"); // PATCH pending
    expect(api.patch).toHaveBeenCalledTimes(1);
    await btnLabel(w, "adminZones.edit BetaZone").trigger("click");
    await btnExact(w, "adminZones.newZone").trigger("click");
    await btnLabel(w, "adminZones.delete BetaZone").trigger("click");
    expect(confirmMock).toHaveBeenCalledTimes(0);
    expect(w.get("#az-name").element.value).toBe("AlphaRenamed");
    mutD[0].res({ data: zone(1, "AlphaRenamed") });
    await flushPromises();
    expect(w.text()).toContain("AlphaRenamed");
    expect(w.text()).toContain("BetaZone");
    expect(w.find("#az-name").exists()).toBe(false); // form closed on success
  });

  it("slow initial fetch landing after a create does not wipe the new zone", async () => {
    const w = track(mount(AdminDeliveryZones, { global: { stubs } }));
    // getD[0] initial fetch still pending; create a zone meanwhile.
    await btnExact(w, "adminZones.newZone").trigger("click");
    await w.get("#az-name").setValue("GammaZone");
    await w.get("#az-polygon").setValue(JSON.stringify(zone(9, "x").polygon));
    await btnExact(w, "adminZones.createBtn").trigger("click");
    expect(api.post).toHaveBeenCalledTimes(1);
    mutD[0].res({ data: zone(3, "GammaZone") });
    await flushPromises();
    getD[0].res({ data: [] });
    await flushPromises();
    expect(w.text()).toContain("GammaZone");
  });
});

const section = (id, name) => ({ id, name, color: "#f59e0b", tables: [], servers: [] });
const mountSections = async () => {
  const w = track(mount(OwnerFloorSections, { props: { tables: [] }, global: { stubs } }));
  getD[0].res({ data: { sections: [section(1, "AlphaSection"), section(2, "BetaSection")] } });
  getD[1].res({ data: { staff: [] } });
  await flushPromises();
  return w;
};

describe("heavy50-a OwnerFloorSections single-lock + stale fetch", () => {
  it("edit cannot switch mid-save and delete cannot race the save", async () => {
    const w = await mountSections();
    await btnLabel(w, "common.edit AlphaSection").trigger("click");
    const editInput = w.findAll('input[aria-label="ownerSections.namePlaceholder"]')[0];
    await editInput.setValue("AlphaRenamed");
    await btnExact(w, "common.save").trigger("click"); // PATCH pending
    expect(api.patch).toHaveBeenCalledTimes(1);
    await btnLabel(w, "common.edit BetaSection").trigger("click");
    await btnLabel(w, "common.delete BetaSection").trigger("click");
    const yes = btnExact(w, "ownerSections.deleteYes");
    if (yes) await yes.trigger("click");
    expect(api.delete).toHaveBeenCalledTimes(0);
    expect(w.findAll('input[aria-label="ownerSections.namePlaceholder"]')[0].element.value).toBe("AlphaRenamed");
    mutD[0].res({ data: {} });
    await flushPromises(); // refetch sections pending
    getD.at(-1).res({ data: { sections: [section(1, "AlphaRenamed"), section(2, "BetaSection")] } });
    await flushPromises();
    expect(w.text()).toContain("AlphaRenamed");
    expect(w.text()).toContain("BetaSection");
  });

  it("remove serializes: second row delete cannot race the first DELETE", async () => {
    const w = await mountSections();
    await btnLabel(w, "common.delete AlphaSection").trigger("click");
    const yesBtn = btnExact(w, "ownerSections.deleteYes");
    yesBtn.trigger("click"); yesBtn.trigger("click"); // double-click before re-render
    await flushPromises();
    expect(api.delete).toHaveBeenCalledTimes(1);
    await btnLabel(w, "common.delete BetaSection").trigger("click");
    const yes = btnExact(w, "ownerSections.deleteYes");
    if (yes) await yes.trigger("click");
    expect(api.delete).toHaveBeenCalledTimes(1);
    mutD[0].res({ data: {} });
    await flushPromises(); // refetch pending
    getD.at(-1).res({ data: { sections: [section(2, "BetaSection")] } });
    await flushPromises();
    expect(w.text()).not.toContain("AlphaSection");
    expect(w.text()).toContain("BetaSection");
  });

  it("slow initial fetch landing after a create does not wipe the new section", async () => {
    const w = track(mount(OwnerFloorSections, { props: { tables: [] }, global: { stubs } }));
    // getD[0] sections + getD[1] staff pending; create meanwhile.
    getD[1].res({ data: { staff: [] } });
    await btnsExact(w, "ownerSections.add")[0].trigger("click");
    const nameInput = w.find('input[aria-label="ownerSections.namePlaceholder"]');
    await nameInput.setValue("GammaSection");
    await btnExact(w, "common.save").trigger("click");
    expect(api.post).toHaveBeenCalledTimes(1);
    mutD[0].res({ data: {} });
    await flushPromises(); // create refetch pending (getD[2])
    getD[2].res({ data: { sections: [section(3, "GammaSection")] } });
    await flushPromises();
    getD[0].res({ data: { sections: [] } }); // stale initial fetch
    await flushPromises();
    expect(w.text()).toContain("GammaSection");
  });
});
