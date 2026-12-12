import { describe, it, expect, vi, beforeEach } from "vitest";
import { mount, flushPromises } from "@vue/test-utils";

vi.mock("../../composables/useI18n", () => ({
  useI18n: () => ({ t: (k, p) => (p ? `${k}:${JSON.stringify(p)}` : k) }),
}));
const get = vi.fn();
const post = vi.fn();
vi.mock("../../lib/api", () => ({ default: { get: (...a) => get(...a), post: (...a) => post(...a) } }));

import DriverAssignPicker from "../DriverAssignPicker.vue";

const mountIt = () => mount(DriverAssignPicker, {
  props: {
    loadUrl: "/admin/drivers/",
    assignUrl: "/admin/delivery-jobs/5/action/",
    assignBody: { action: "assign" },
    fmtMoney: (v) => `${v} MAD`,
  },
});

describe("DriverAssignPicker", () => {
  beforeEach(() => { get.mockReset(); post.mockReset(); });

  it("lists candidates with online/distance/cash/rating and confirms assign", async () => {
    get.mockResolvedValue({ data: { results: [
      { id: 9, name: "Youssef", approved: true, is_online: true, avg_rating: 4.9 },
    ] } });
    post.mockResolvedValue({ data: { ok: true } });
    const w = mountIt();
    await w.find("button").trigger("click");
    await flushPromises();
    expect(w.text()).toContain("Youssef");
    expect(w.text()).toContain("driverAssign.online");
    const candidate = w.findAll("button").find((b) => b.text().includes("Youssef"));
    expect(candidate.classes().join(" ")).toContain("min-h-[44px]");
    await candidate.trigger("click");
    await w.findAll("button").find((b) => b.text().includes("driverAssign.confirmCta")).trigger("click");
    await flushPromises();
    expect(post).toHaveBeenCalledWith("/admin/delivery-jobs/5/action/",
      { action: "assign", driver_id: 9 });
    expect(w.emitted("assigned")).toBeTruthy();
  });

  it("offline owner candidate needs override_reason before confirm", async () => {
    get.mockResolvedValue({ data: { drivers: [
      { id: 11, name: "Offline Omar", is_driver_online: false, gps_fresh: false,
        has_active_job: false, cash_at_cap: false, assignable: false },
      { id: 12, name: "Busy Badr", is_driver_online: true, gps_fresh: true,
        has_active_job: true, cash_at_cap: false, assignable: false },
    ] } });
    post.mockResolvedValue({ data: { ok: true } });
    const w = mountIt();
    await w.find("button").trigger("click");
    await flushPromises();
    const busy = w.findAll("button").find((b) => b.text().includes("Busy Badr"));
    expect(busy.attributes("disabled")).toBeDefined();
    await w.findAll("button").find((b) => b.text().includes("Offline Omar")).trigger("click");
    const confirm = w.findAll("button")
      .find((b) => b.text().includes("driverAssign.confirmCta"));
    expect(confirm.attributes("disabled")).toBeDefined();
    await w.find("input").setValue("known driver, called him");
    expect(confirm.attributes("disabled")).toBeUndefined();
    await confirm.trigger("click");
    await flushPromises();
    expect(post).toHaveBeenCalledWith("/admin/delivery-jobs/5/action/",
      { action: "assign", driver_id: 11, override_reason: "known driver, called him" });
  });

  it("404 candidates = honest unavailable, no crash", async () => {
    get.mockRejectedValue({ response: { status: 404 } });
    const w = mountIt();
    await w.find("button").trigger("click");
    await flushPromises();
    expect(w.text()).toContain("driverAssign.unavailable");
  });
});
