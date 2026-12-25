// Heavy46-A UI (25 Dec 2026) — residuals + fresh same-class gaps:
// 1. OwnerLoyalty dirty-forever: the dirty baseline was a raw JSON
//    snapshot, so reverting a field to a numerically identical
//    respelling ("0.050" for saved "0.05") stayed dirty forever and
//    onActivated revalidate never applied fresh server config again.
// 2. MenuPhotoImportDialog force-close: parent closing + reopening
//    while extract/confirm was in flight kept the old session
//    (reset no-opped while busy) — the reopened dialog was trapped
//    busy and the old result landed in the new session.
// 3. AdminFlashSales toggle/delete: no in-handler guard and a single
//    busyId overwritten by the second action, whose busy state the
//    first action's finally then cleared (re-toggle mid-PATCH from
//    stale is_active / delete racing a toggle).
// 4. AdminDriverScaleBoard run(): no guard, single busyId overwritten
//    across incident/shift actions — add-shift re-enabled mid-POST
//    (duplicate shift) once another action overwrote the lock.
import { describe, expect, it, vi, beforeEach } from "vitest";
import { mount, flushPromises } from "@vue/test-utils";
import { setActivePinia, createPinia } from "pinia";
import { defineComponent, h, KeepAlive, ref } from "vue";

const getD = [];
const postD = [];
const patchD = [];
const deleteD = [];
const defer = (q) => new Promise((res, rej) => q.push({ res, rej }));
vi.mock("../../lib/api", () => ({
  extractApiErrorMessage: (err, fallback = "") => fallback,
  default: {
    get: vi.fn(() => defer(getD)),
    post: vi.fn(() => defer(postD)),
    patch: vi.fn(() => defer(patchD)),
    delete: vi.fn(() => defer(deleteD)),
  },
}));
vi.mock("../../composables/useI18n", () => ({
  useI18n: () => ({
    t: (k, p) => (p ? `${k}(${JSON.stringify(p)})` : k),
    formatNumber: (v) => String(v),
    currentLocale: { value: "en" },
  }),
}));
vi.mock("../../lib/staleCache", () => ({
  readCache: () => null,
  isFresh: () => false,
  writeCache: () => {},
}));

import api from "../../lib/api";
import OwnerLoyalty from "../../pages/OwnerLoyalty.vue";
import MenuPhotoImportDialog from "../../components/MenuPhotoImportDialog.vue";
import AdminFlashSales from "../../pages/AdminFlashSales.vue";
import AdminDriverScaleBoard from "../../components/AdminDriverScaleBoard.vue";

const stubs = { AppIcon: { template: "<i />" } };
const btnByText = (w, text) => w.findAll("button").find((b) => b.text().includes(text));
const btnByLabel = (w, label) =>
  w.findAll("button").find((b) => b.attributes("aria-label") === label);

beforeEach(() => {
  getD.length = 0;
  postD.length = 0;
  patchD.length = 0;
  deleteD.length = 0;
  document.body.innerHTML = "";
  localStorage.clear();
  setActivePinia(createPinia());
  vi.clearAllMocks();
  api.get.mockImplementation(() => defer(getD));
  api.post.mockImplementation(() => defer(postD));
  api.patch.mockImplementation(() => defer(patchD));
  api.delete.mockImplementation(() => defer(deleteD));
});

describe("heavy46-a OwnerLoyalty dirty-forever respelling", () => {
  const config = (overrides = {}) => ({
    enabled: true,
    points_per_unit: 10,
    redeem_threshold: 100,
    points_value: "0.05",
    tier_enabled: true,
    tier_silver_threshold: 500,
    tier_gold_threshold: 2000,
    tier_silver_multiplier: "1.50",
    tier_gold_multiplier: "2.00",
    first_order_bonus_points: 50,
    birthday_bonus_points: 100,
    stats: { enrolled_customers: 3, total_points_issued: 900 },
    ...overrides,
  });

  const mountKeptAlive = async () => {
    let calls = 0;
    api.get.mockImplementation(() => {
      calls += 1;
      return Promise.resolve({
        data: calls === 1 ? config() : config({ points_per_unit: 99 }),
      });
    });
    const show = ref(true);
    const Host = defineComponent({
      setup: () => () =>
        h(KeepAlive, null, {
          default: () => (show.value ? h(OwnerLoyalty) : h("div", "away")),
        }),
    });
    const w = mount(Host, { global: { stubs } });
    await flushPromises();
    const revisit = async () => {
      show.value = false;
      await flushPromises();
      show.value = true;
      await flushPromises();
    };
    return { w, revisit };
  };

  it("reverting to an equivalent respelling clears dirty; revalidate applies fresh config", async () => {
    const { w, revisit } = await mountKeptAlive();
    expect(w.find("#loyalty-points-per-unit").element.value).toBe("10");
    // Type the same value back with a trailing zero: numerically the
    // saved config, so the form is not dirty.
    await w.find("#loyalty-points-value").setValue("0.050");
    await revisit();
    expect(w.find("#loyalty-points-per-unit").element.value).toBe("99");
    w.unmount();
  });

  it("a real unsaved edit still survives revalidate (pin)", async () => {
    const { w, revisit } = await mountKeptAlive();
    await w.find("#loyalty-points-value").setValue("0.06");
    await revisit();
    expect(w.find("#loyalty-points-per-unit").element.value).toBe("10");
    expect(w.find("#loyalty-points-value").element.value).toBe("0.06");
    w.unmount();
  });
});

describe("heavy46-a MenuPhotoImportDialog force-close session", () => {
  const mountDialog = () =>
    mount(MenuPhotoImportDialog, {
      props: { open: true },
      global: { stubs },
      attachTo: document.body,
    });
  const bodyBtn = (text) =>
    [...document.body.querySelectorAll("button")].find((b) =>
      b.textContent.includes(text)
    );

  it("force-close + reopen during extract starts a fresh session; old result does not land", async () => {
    const w = mountDialog();
    w.vm.selectedFile = { name: "menu.jpg" };
    await flushPromises();
    bodyBtn("photoImport.readPhoto").click();
    await flushPromises();
    expect(postD.length).toBe(1);
    expect(document.body.textContent).toContain("photoImport.reading");
    // Parent force-closes (close path itself is busy-guarded) and reopens.
    await w.setProps({ open: false });
    await w.setProps({ open: true });
    await flushPromises();
    // Fresh pick session, not trapped busy by the old extract.
    expect(document.body.textContent).toContain("photoImport.choosePhoto");
    expect(document.body.textContent).not.toContain("photoImport.reading");
    const closeBtn = document.body.querySelector('[aria-label="common.close"]');
    expect(closeBtn.disabled).toBe(false);
    // The old extract resolves late — its review must not land here.
    postD[0].res({
      data: { categories: [{ name: "Cat", dishes: [{ name: "DishX", price: 10 }] }] },
    });
    await flushPromises();
    expect(document.body.textContent).not.toContain("photoImport.reviewHint");
    expect(document.body.textContent).toContain("photoImport.choosePhoto");
    w.unmount();
  });

  it("force-close + reopen during confirm: done stage does not land, imported still emitted once", async () => {
    const w = mountDialog();
    w.vm.selectedFile = { name: "menu.jpg" };
    await flushPromises();
    bodyBtn("photoImport.readPhoto").click();
    postD[0].res({
      data: { categories: [{ name: "Cat", dishes: [{ name: "DishX", price: 10 }] }] },
    });
    await flushPromises();
    expect(document.body.textContent).toContain("photoImport.reviewHint");
    bodyBtn("photoImport.confirmDrafts").click();
    await flushPromises();
    expect(postD.length).toBe(2);
    await w.setProps({ open: false });
    await w.setProps({ open: true });
    await flushPromises();
    expect(document.body.textContent).toContain("photoImport.choosePhoto");
    postD[1].res({ data: { created_dishes: 1, created_categories: 1, skipped: 0 } });
    await flushPromises();
    // New session stays on pick; the server-side import still happened,
    // so the parent must hear imported exactly once to refresh.
    expect(document.body.textContent).not.toContain("photoImport.done");
    expect(document.body.textContent).toContain("photoImport.choosePhoto");
    expect(w.emitted("imported")).toHaveLength(1);
    w.unmount();
  });
});

describe("heavy46-a AdminFlashSales toggle/delete lock", () => {
  const sale = (id, name) => ({
    id,
    name,
    discount_value: 15,
    is_live: true,
    is_active: true,
    description: "",
    active_from: "2026-09-05T00:00:00Z",
    active_until: "2026-09-08T00:00:00Z",
    redemption_count: 0,
    max_redemptions: null,
  });
  const mountSales = async () => {
    api.get.mockImplementation(() =>
      Promise.resolve({ data: [sale(1, "SaleA"), sale(2, "SaleB")] })
    );
    const w = mount(AdminFlashSales, { global: { stubs } });
    await flushPromises();
    return w;
  };

  it("second sale cannot toggle while the first is in flight; lock frees after", async () => {
    const w = await mountSales();
    await btnByLabel(w, "adminFlashSales.pause SaleA").trigger("click");
    expect(api.patch).toHaveBeenCalledTimes(1);
    await btnByLabel(w, "adminFlashSales.pause SaleB").trigger("click");
    expect(api.patch).toHaveBeenCalledTimes(1);
    patchD[0].res({ data: { ...sale(1, "SaleA"), is_active: false } });
    await flushPromises();
    await btnByLabel(w, "adminFlashSales.pause SaleB").trigger("click");
    expect(api.patch).toHaveBeenCalledTimes(2);
    patchD[1].res({ data: { ...sale(2, "SaleB"), is_active: false } });
    await flushPromises();
    w.unmount();
  });

  it("delete cannot run while a toggle is in flight; runs after it settles", async () => {
    const w = await mountSales();
    await btnByLabel(w, "adminFlashSales.pause SaleA").trigger("click");
    expect(api.patch).toHaveBeenCalledTimes(1);
    await btnByLabel(w, "adminFlashSales.delete SaleB").trigger("click");
    await btnByText(w, "adminFlashSales.deleteYes").trigger("click");
    expect(api.delete).not.toHaveBeenCalled();
    patchD[0].res({ data: { ...sale(1, "SaleA"), is_active: false } });
    await flushPromises();
    await btnByText(w, "adminFlashSales.deleteYes").trigger("click");
    expect(api.delete).toHaveBeenCalledTimes(1);
    deleteD[0].res({ data: {} });
    await flushPromises();
    w.unmount();
  });
});

describe("heavy46-a AdminDriverScaleBoard action lock", () => {
  const mountBoard = async () => {
    api.get.mockImplementation((url) =>
      Promise.resolve({
        data: url.includes("incidents")
          ? {
              incidents: [
                { id: 5, kind: "sos", status: "open", driver_id: 2, driver_name: "Youssef", message: "help", lat: null, lng: null },
              ],
            }
          : {
              shifts: [
                { id: 3, driver_id: 2, driver_name: "Youssef", weekday: 0, start_time: "08:00", end_time: "16:00" },
              ],
            },
      })
    );
    const w = mount(AdminDriverScaleBoard, { global: { stubs } });
    await flushPromises();
    return w;
  };

  it("shift delete cannot run while an incident action is in flight", async () => {
    const w = await mountBoard();
    await btnByText(w, "adminDrivers.incidentAcknowledge").trigger("click");
    expect(api.post).toHaveBeenCalledTimes(1);
    await btnByText(w, "adminDrivers.shiftDelete").trigger("click");
    expect(api.delete).not.toHaveBeenCalled();
    postD[0].res({ data: {} });
    await flushPromises();
    await btnByText(w, "adminDrivers.shiftDelete").trigger("click");
    expect(api.delete).toHaveBeenCalledTimes(1);
    deleteD[0].res({ data: {} });
    await flushPromises();
    w.unmount();
  });

  it("add-shift cannot be duplicated by overwriting the lock with another action", async () => {
    const w = await mountBoard();
    await w.find('input[type="number"]').setValue("2");
    await btnByText(w, "adminDrivers.shiftAdd").trigger("click");
    expect(api.post).toHaveBeenCalledTimes(1);
    // Another action must not steal the lock and re-enable add-shift.
    await btnByText(w, "adminDrivers.incidentAcknowledge").trigger("click");
    expect(api.post).toHaveBeenCalledTimes(1);
    await btnByText(w, "adminDrivers.shiftAdd").trigger("click");
    expect(api.post).toHaveBeenCalledTimes(1);
    postD[0].res({ data: {} });
    await flushPromises();
    w.unmount();
  });
});
