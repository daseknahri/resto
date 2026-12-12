import { describe, it, expect, vi, beforeEach } from "vitest";
import { mount, flushPromises } from "@vue/test-utils";

vi.mock("../../composables/useI18n", () => ({
  useI18n: () => ({ t: (k) => k, currentLocale: { value: "en" } }),
}));
vi.mock("../../lib/api", () => ({
  default: { get: vi.fn(), post: vi.fn(), delete: vi.fn() },
  extractApiErrorMessage: (err, fallback) => fallback,
}));
import api from "../../lib/api";
import AdminDriverScaleBoard from "../AdminDriverScaleBoard.vue";

describe("AdminDriverScaleBoard", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.get.mockImplementation((url) => Promise.resolve({
      data: url.includes("incidents")
        ? { incidents: [{ id: 5, kind: "sos", status: "open", driver_id: 2, driver_name: "Youssef", message: "help", lat: 33.6, lng: -7.6 }] }
        : { shifts: [{ id: 3, driver_id: 2, driver_name: "Youssef", weekday: 0, start_time: "08:00", end_time: "16:00" }] },
    }));
    api.post.mockResolvedValue({ data: {} });
  });

  it("lists open SOS + shifts and acknowledges incident", async () => {
    const w = mount(AdminDriverScaleBoard);
    await flushPromises();
    expect(w.text()).toContain("sos");
    expect(w.text()).toContain("Youssef");
    expect(w.text()).toContain("driver.weekdayMon");
    const ack = w.findAll("button").find((b) => b.text().includes("adminDrivers.incidentAcknowledge"));
    await ack.trigger("click");
    await flushPromises();
    expect(api.post).toHaveBeenCalledWith("/admin/driver-incidents/5/action/", { action: "acknowledge" });
  });
});
