/**
 * Unit tests for DriverCashHeldPanel + DriverQueueStatus (Wave D-A):
 * cash-held visibility (red > 0, cap bar, over-cap, hand-in form, pending
 * code, unavailable state) and queued/failed action visibility with retry.
 */
import { describe, it, expect, vi, beforeEach } from "vitest";
import { mount, flushPromises } from "@vue/test-utils";
import { setActivePinia, createPinia } from "pinia";

vi.mock("../../composables/useI18n", () => ({
  useI18n: () => ({
    t: (k, p) => (p ? `${k}(${JSON.stringify(p)})` : k),
    currentLocale: { value: "en" },
  }),
}));

vi.mock("../../lib/api", () => ({
  default: { get: vi.fn(), post: vi.fn(), patch: vi.fn() },
}));
import api from "../../lib/api";

import DriverCashHeldPanel from "../DriverCashHeldPanel.vue";
import DriverQueueStatus from "../DriverQueueStatus.vue";
import { useDriverCashStore, normalizeCashHeld } from "../../stores/driverCash";
import { useDriverQueueStore } from "../../stores/driverQueue";

const fmtMoney = (v) => `${v} MAD`;

describe("DriverCashHeldPanel", () => {
  beforeEach(() => {
    localStorage.clear();
    vi.clearAllMocks();
    setActivePinia(createPinia());
  });

  it("shows cash held in red with the cap indicator and hand-in CTA", () => {
    const cash = useDriverCashStore();
    cash._apply(normalizeCashHeld({ cash_held: "640", cap: 1000 }));
    const w = mount(DriverCashHeldPanel, { props: { fmtMoney } });
    expect(w.text()).toContain("640 MAD");
    expect(w.find(".text-red-300").exists()).toBe(true);
    expect(w.find('[role="progressbar"]').attributes("aria-valuenow")).toBe("64");
    expect(w.text()).toContain("driver.cashHandInCta");
  });

  it("shows the over-cap warning at the cap", () => {
    const cash = useDriverCashStore();
    cash._apply(normalizeCashHeld({ cash_held: "1000", cap: 1000 }));
    const w = mount(DriverCashHeldPanel, { props: { fmtMoney } });
    expect(w.text()).toContain("driver.cashOverCap");
  });

  it("shows a confirmed zero as no cash, without a hand-in CTA", () => {
    const cash = useDriverCashStore();
    cash._apply(normalizeCashHeld({ cash_held: "0", cap: 1000 }));
    const w = mount(DriverCashHeldPanel, { props: { fmtMoney } });
    expect(w.text()).toContain("0 MAD");
    expect(w.text()).not.toContain("driver.cashHandInCta");
  });

  it("shows the unavailable state when the backend has not landed (404)", () => {
    const cash = useDriverCashStore();
    cash.unavailable = true;
    const w = mount(DriverCashHeldPanel, { props: { fmtMoney } });
    expect(w.text()).toContain("driver.cashHeldUnavailable");
  });

  it("starts a hand-in from the form and then shows the code", async () => {
    const cash = useDriverCashStore();
    cash._apply(normalizeCashHeld({ cash_held: "640", cap: 1000 }));
    api.post.mockResolvedValueOnce({
      data: {
        handin: { id: 3, amount: "640.00", code: "483920", status: "pending" },
        duplicate: false, cash_held: "640.00", cash_cap: "1000.00",
      },
    });
    const w = mount(DriverCashHeldPanel, { props: { fmtMoney } });
    const cta = w.findAll("button").find((b) => b.text().includes("driver.cashHandInCta"));
    await cta.trigger("click");
    expect(w.find("#driver-cash-hand-in-amount").element.value).toBe("640");
    await w.find("form").trigger("submit");
    await flushPromises();
    expect(api.post).toHaveBeenCalledWith(
      "/driver/cash-handin/",
      expect.objectContaining({ amount: "640.00" }),
    );
    expect(w.text()).toContain("483920");
    expect(w.text()).toContain("driver.cashHandInPendingHint");
  });
});

describe("DriverQueueStatus", () => {
  beforeEach(() => {
    // Another test file in the same worker may have flipped navigator.onLine.
    Object.defineProperty(navigator, "onLine", { value: true, configurable: true });
    localStorage.clear();
    vi.clearAllMocks();
    setActivePinia(createPinia());
  });

  it("renders nothing when the queue is empty", () => {
    const w = mount(DriverQueueStatus, { props: { fmtMoney } });
    expect(w.text()).toBe("");
  });

  it("lists queued and failed actions with cash/photo summary and retry", async () => {
    const queue = useDriverQueueStore();
    queue.enqueue({
      kind: "delivered",
      jobId: 7,
      payload: { status: "delivered", cash_collected: "85" },
      photo: { name: "p.jpg", type: "image/jpeg", size: 10, dataUrl: "data:image/jpeg;base64,AA==" },
    });
    const failed = queue.enqueue({ kind: "accept", jobId: 9 });
    failed.state = "failed";
    const w = mount(DriverQueueStatus, { props: { fmtMoney } });
    expect(w.text()).toContain("driver.queueKindDelivered");
    expect(w.text()).toContain("85 MAD");
    expect(w.text()).toContain("driver.queuePhotoSaved");
    expect(w.text()).toContain("driver.queueQueued");
    expect(w.text()).toContain("driver.queueFailed");

    api.patch.mockResolvedValue({ data: {} });
    api.post.mockResolvedValue({ data: {} });
    const retry = w.findAll("button").find((b) => b.text().includes("driver.queueRetry"));
    await retry.trigger("click");
    await flushPromises();
    expect(queue.entries).toHaveLength(0);
  });
});
