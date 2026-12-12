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
  cash_held: "640.00",
  cash_cap: "1000.00",
  at_cap: false,
  overdue: false,
  oldest_outstanding_at: new Date(Date.now() - 9 * 3600000).toISOString(),
  oldest_age_hours: 9.2,
  pending_handin_total: "640.00",
  by_tenant: [{ tenant_id: 7, cash_held: "640.00", pending_handin: "640.00" }],
  ...overrides,
});
const boardPayload = (drivers, pending = []) => ({
  drivers,
  pending_handins: pending,
  topup_attention: [],
  cash_cap: "1000.00",
  deadline: "end_of_day",
  generated_at: new Date().toISOString(),
});
const pendingHandIn = { id: 12, driver_id: 5, amount: "640.00", code: "483920", status: "pending" };

describe("AdminDriverCashBoard", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    setActivePinia(createPinia());
  });

  it("lists outstanding cash per driver, aged, with the total", async () => {
    api.get.mockResolvedValueOnce({
      data: boardPayload(
        [boardRow(), boardRow({ driver_id: 6, driver_name: "Sara", cash_held: "120.00", pending_handin_total: "0.00" })],
        [pendingHandIn],
      ),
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

  it("confirms a hand-in in two steps via the action endpoint, then refreshes", async () => {
    api.get
      .mockResolvedValueOnce({ data: boardPayload([boardRow()], [pendingHandIn]) })
      .mockResolvedValueOnce({ data: boardPayload([]) });
    api.post.mockResolvedValueOnce({ data: { ok: true, handin: { id: 12, status: "confirmed" } } });
    const w = mount(AdminDriverCashBoard, { props: { fmtMoney } });
    await flushPromises();

    const start = w.findAll("button").find((b) => b.text().includes("cashConfirmStartCta"));
    await start.trigger("click");
    const confirm = w.findAll("button").find((b) => b.text().includes("cashConfirmCta"));
    await confirm.trigger("click");
    await flushPromises();

    expect(api.post).toHaveBeenCalledWith(
      "/admin/driver-cash/handins/12/action/",
      { action: "confirm" },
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
  it("rejects a hand-in in two steps via the action endpoint", async () => {
    api.get
      .mockResolvedValueOnce({ data: boardPayload([boardRow()], [pendingHandIn]) })
      .mockResolvedValueOnce({ data: boardPayload([boardRow()]) });
    api.post.mockResolvedValueOnce({ data: { ok: true, handin: { id: 12, status: "rejected" } } });
    const w = mount(AdminDriverCashBoard, { props: { fmtMoney } });
    await flushPromises();
    const start = w.findAll("button").find((b) => b.text().includes("cashRejectStartCta"));
    await start.trigger("click");
    const reject = w.findAll("button").find((b) => b.text().includes("cashRejectCta"));
    await reject.trigger("click");
    await flushPromises();
    expect(api.post).toHaveBeenCalledWith(
      "/admin/driver-cash/handins/12/action/",
      { action: "reject" },
    );
  });
});
