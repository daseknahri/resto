/**
 * Unit tests for AdminDriverCashBoard (Wave D-A D5 admin half): outstanding
 * cash per driver aged, hand-in confirm flow, graceful 404.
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

import AdminDriverCashBoard from "../AdminDriverCashBoard.vue";

const fmtMoney = (v) => `${v} MAD`;
const boardRow = (overrides = {}) => ({
  driver_id: 5,
  driver_name: "Youssef",
  phone: "+212600000000",
  cash_held: "640.00",
  cap: "1000.00",
  deadline: "2026-12-12T23:59:00Z",
  aged_since: new Date(Date.now() - 9 * 3600000).toISOString(),
  pending_hand_in: { id: 12, amount: "640.00", code: "483920" },
  ...overrides,
});

describe("AdminDriverCashBoard", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    setActivePinia(createPinia());
  });

  it("lists outstanding cash per driver, aged, with the total", async () => {
    api.get.mockResolvedValueOnce({
      data: { results: [boardRow(), boardRow({ driver_id: 6, driver_name: "Sara", cash_held: "120.00", pending_hand_in: null })], total_outstanding: "760.00" },
    });
    const w = mount(AdminDriverCashBoard, { props: { fmtMoney } });
    await flushPromises();
    expect(api.get).toHaveBeenCalledWith("/admin/driver-cash/");
    expect(w.text()).toContain("Youssef");
    expect(w.text()).toContain("640 MAD");
    expect(w.text()).toContain("760 MAD");
    expect(w.text()).toContain('"hours":9');
    expect(w.text()).toContain("483920");
    expect(w.text()).toContain("adminDrivers.cashAwaitingHandIn");
  });

  it("confirms a hand-in in two steps with an idempotency key, then refreshes", async () => {
    api.get
      .mockResolvedValueOnce({ data: { results: [boardRow()], total_outstanding: "640.00" } })
      .mockResolvedValueOnce({ data: { results: [], total_outstanding: "0" } });
    api.post.mockResolvedValueOnce({ data: { status: "confirmed" } });
    const w = mount(AdminDriverCashBoard, { props: { fmtMoney } });
    await flushPromises();

    const start = w.findAll("button").find((b) => b.text().includes("cashConfirmStartCta"));
    await start.trigger("click");
    const confirm = w.findAll("button").find((b) => b.text().includes("cashConfirmCta"));
    await confirm.trigger("click");
    await flushPromises();

    expect(api.post).toHaveBeenCalledWith(
      "/admin/driver-cash/hand-ins/12/confirm/",
      expect.objectContaining({ amount: "640.00", idempotency_key: expect.any(String) }),
    );
    expect(w.text()).toContain("adminDrivers.cashBoardEmpty");
  });

  it("renders the unavailable note on 404 instead of breaking", async () => {
    api.get.mockRejectedValueOnce(
      Object.assign(new Error("404"), { response: { status: 404, data: {} } }),
    );
    const w = mount(AdminDriverCashBoard, { props: { fmtMoney } });
    await flushPromises();
    expect(w.text()).toContain("adminDrivers.cashBoardUnavailable");
  });

  it("shows an error with retry on other failures", async () => {
    api.get.mockRejectedValueOnce(new Error("Network Error"));
    const w = mount(AdminDriverCashBoard, { props: { fmtMoney } });
    await flushPromises();
    expect(w.text()).toContain("adminDrivers.cashBoardError");
    expect(w.text()).toContain("common.retry");
  });
});
