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
    loadUrl: "/admin/delivery-jobs/5/assign-candidates/",
    assignUrl: "/admin/delivery-jobs/5/assign/",
    fmtMoney: (v) => `${v} MAD`,
  },
});

describe("DriverAssignPicker", () => {
  beforeEach(() => { get.mockReset(); post.mockReset(); });

  it("lists candidates with online/distance/cash/rating and confirms assign", async () => {
    get.mockResolvedValue({ data: { candidates: [
      { driver_id: 9, name: "Youssef", is_online: true, distance_km: 1.2, cash_held: "300", rating: 4.9 },
    ] } });
    post.mockResolvedValue({ data: { ok: true } });
    const w = mountIt();
    await w.find("button").trigger("click");
    await flushPromises();
    expect(w.text()).toContain("Youssef");
    expect(w.text()).toContain("driverAssign.cashHeld");
    const candidate = w.findAll("button").find((b) => b.text().includes("Youssef"));
    expect(candidate.classes().join(" ")).toContain("min-h-[44px]");
    await candidate.trigger("click");
    await w.findAll("button").find((b) => b.text().includes("driverAssign.confirmCta")).trigger("click");
    await flushPromises();
    expect(post).toHaveBeenCalledWith("/admin/delivery-jobs/5/assign/", { driver_id: 9 });
    expect(w.emitted("assigned")).toBeTruthy();
  });

  it("404 candidates = honest unavailable, no crash", async () => {
    get.mockRejectedValue({ response: { status: 404 } });
    const w = mountIt();
    await w.find("button").trigger("click");
    await flushPromises();
    expect(w.text()).toContain("driverAssign.unavailable");
  });
});
