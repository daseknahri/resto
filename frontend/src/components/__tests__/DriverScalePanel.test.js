/**
 * Wave D-D DriverScalePanel: destination filter, shifts, support/SOS.
 */
import { describe, it, expect, vi, beforeEach } from "vitest";
import { mount, flushPromises } from "@vue/test-utils";

vi.mock("../../composables/useI18n", () => ({
  useI18n: () => ({
    t: (k, p) => (p ? `${k}(${JSON.stringify(p)})` : k),
    currentLocale: { value: "en" },
  }),
}));

vi.mock("../../lib/api", () => ({
  default: { get: vi.fn(), post: vi.fn(), patch: vi.fn(), delete: vi.fn() },
  extractApiErrorMessage: (err, fallback) => fallback,
}));
import api from "../../lib/api";
import DriverScalePanel from "../DriverScalePanel.vue";

const scale = {
  destination_lat: 33.6, destination_lng: -7.6,
  destination_label: "Home", destination_radius_km: 3,
  destination_filter_enabled: true,
  support_phone: "+212612345678",
  support_whatsapp_url: "https://wa.me/212612345678",
  shift_has_schedule: true, shift_in_shift: true,
  max_active_jobs: 2,
};

describe("DriverScalePanel", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.get.mockResolvedValue({
      data: { shifts: [{ id: 1, weekday: 0, start_time: "08:00", end_time: "16:00" }] },
    });
  });

  it("renders destination, shift, support links and SOS", async () => {
    const w = mount(DriverScalePanel, {
      props: { scale, activeJobs: [{ id: 1 }, { id: 2 }], activeJobId: 1 },
    });
    await flushPromises();
    expect(w.text()).toContain("driver.destinationFilterOn");
    expect(w.text()).toContain("driver.shiftInShift");
    expect(w.text()).toContain("driver.stackedCount");
    expect(w.find('a[href="tel:+212612345678"]').exists()).toBe(true);
    expect(w.find('a[href="https://wa.me/212612345678"]').exists()).toBe(true);
    expect(w.find('[data-testid="driver-sos"]').exists()).toBe(true);
  });

  it("SOS needs a confirm tap then posts once with idempotency key", async () => {
    api.post.mockResolvedValue({ data: { incident: { id: 5 } } });
    const w = mount(DriverScalePanel, {
      props: { scale, activeJobs: [{ id: 1 }], activeJobId: 1 },
    });
    await flushPromises();
    const sos = w.find('[data-testid="driver-sos"]');
    await sos.trigger("click");
    expect(api.post).not.toHaveBeenCalled();
    expect(sos.text()).toContain("driver.sosConfirm");
    await sos.trigger("click");
    await flushPromises();
    expect(api.post).toHaveBeenCalledTimes(1);
    const [url, payload] = api.post.mock.calls[0];
    expect(url).toBe("/driver/support/");
    expect(payload.kind).toBe("sos");
    expect(payload.job_id).toBe(1);
    expect(payload.idempotency_key).toBeTruthy();
    expect(w.text()).toContain("driver.sosSent");
  });

  it("adds a shift through the API", async () => {
    api.post.mockResolvedValue({ data: { id: 2 } });
    const w = mount(DriverScalePanel, { props: { scale, activeJobs: [] } });
    await flushPromises();
    const add = w.findAll("button").find((b) => b.text().includes("driver.shiftAdd"));
    await add.trigger("click");
    await flushPromises();
    expect(api.post).toHaveBeenCalledWith("/driver/shifts/", {
      weekday: 0, start_time: "08:00", end_time: "16:00", is_active: true,
    });
  });
});
