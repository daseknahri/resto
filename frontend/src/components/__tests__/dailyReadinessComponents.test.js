/**
 * Daily-readiness component tests: owner hand-in confirm, returned/frozen
 * exception panel, admin commission settle.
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
vi.mock("../../composables/useConfirmModal", () => ({
  useConfirmModal: () => ({ confirm: vi.fn(async () => true) }),
}));
vi.mock("../../composables/usePromptModal", () => ({
  usePromptModal: () => ({ prompt: vi.fn(async () => "food spoiled") }),
}));
import api from "../../lib/api";
import OwnerDriverCashHandIn from "../OwnerDriverCashHandIn.vue";
import DeliveryExceptionPanel from "../DeliveryExceptionPanel.vue";
import AdminCommissionSettle from "../AdminCommissionSettle.vue";

const fmtMoney = (v) => `${v} MAD`;

describe("OwnerDriverCashHandIn", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    setActivePinia(createPinia());
  });

  it("lists pending hand-ins without codes and confirms by code", async () => {
    api.get
      .mockResolvedValueOnce({
        data: {
          results: [
            { id: 9, driver_id: 5, driver_name: "Youssef", amount: "140.00", status: "pending", created_at: new Date().toISOString() },
          ],
        },
      })
      .mockResolvedValueOnce({ data: { results: [] } });
    api.post.mockResolvedValueOnce({
      data: { ok: true, handin: { id: 9, driver_id: 5, driver_name: "Youssef", amount: "140.00", status: "confirmed", confirmed_by_role: "owner" } },
    });
    const w = mount(OwnerDriverCashHandIn, {
      props: { heldByDriver: [{ driverId: 5, driverName: "Youssef", amount: 140 }] },
    });
    await flushPromises();
    expect(api.get).toHaveBeenCalledWith("/owner/driver-cash-handin/");
    expect(w.text()).toContain("Youssef");
    expect(w.text()).toContain("dailyReady.handinHeldTitle");

    await w.find("input").setValue("246810");
    const confirmBtn = w.findAll("button").find((b) => b.text().includes("handinConfirm"));
    await confirmBtn.trigger("click");
    await flushPromises();
    expect(api.post).toHaveBeenCalledWith("/owner/driver-cash-handin/confirm/", { code: "246810" });
    expect(w.emitted("confirmed")).toBeTruthy();
    expect(w.text()).toContain("handinConfirmedBy");
  });

  it("reject degrades gracefully when the endpoint does not exist yet", async () => {
    api.get.mockResolvedValueOnce({
      data: { results: [{ id: 9, driver_id: 5, driver_name: "Youssef", amount: "10.00", created_at: new Date().toISOString() }] },
    });
    api.post.mockRejectedValueOnce({ response: { status: 404, data: {} } });
    const w = mount(OwnerDriverCashHandIn);
    await flushPromises();
    const rejectBtn = w.findAll("button").find((b) => b.text().includes("handinReject"));
    await rejectBtn.trigger("click");
    await flushPromises();
    expect(w.text()).toContain("handinRejectFailed");
  });
});

describe("DeliveryExceptionPanel", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    setActivePinia(createPinia());
  });

  it("returned: emits confirm_return with refund and redispatch outcomes", async () => {
    const w = mount(DeliveryExceptionPanel, {
      props: {
        job: { id: 3, status: "returned", returned_at: new Date(Date.now() - 3600000).toISOString() },
        mode: "owner",
        orderId: 44,
        order: { amount_paid: "90.00", payment_status: "paid" },
        fmtMoney,
      },
    });
    expect(w.text()).toContain("returnedTitle");
    expect(w.text()).toContain("returnedRefundState");
    const buttons = w.findAll("button");
    await buttons[0].trigger("click");
    await buttons[1].trigger("click");
    expect(w.emitted("action")).toEqual([
      ["confirm_return", { outcome: "refund_cancel" }],
      ["confirm_return", { outcome: "redispatch" }],
    ]);
  });

  it("frozen: fail emits reason; age escalates", async () => {
    const w = mount(DeliveryExceptionPanel, {
      props: {
        job: { id: 4, status: "frozen", frozen_at: new Date(Date.now() - 3 * 3600000).toISOString(), driver_id: 5 },
        mode: "admin",
        fmtMoney,
      },
      global: { stubs: { DriverAssignPicker: true } },
    });
    expect(w.text()).toContain("frozenTitle");
    expect(w.text()).toContain("exceptionEscalated");
    const failBtn = w.findAll("button").find((b) => b.text().includes("frozenFail"));
    await failBtn.trigger("click");
    await flushPromises();
    expect(w.emitted("action")).toEqual([["resolve_frozen_fail", { reason: "food spoiled" }]]);
  });

  it("renders nothing for non-exception jobs", () => {
    const w = mount(DeliveryExceptionPanel, {
      props: { job: { id: 1, status: "delivered" }, fmtMoney },
    });
    expect(w.text()).toBe("");
  });
});

describe("AdminCommissionSettle", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    setActivePinia(createPinia());
  });

  it("settles all outstanding when amount is empty", async () => {
    api.post.mockResolvedValueOnce({ data: { ok: true } });
    const w = mount(AdminCommissionSettle, {
      props: { tenants: [{ id: 12, name: "Chez Hassan" }] },
    });
    await w.find("select").setValue("12");
    const inputs = w.findAll("input");
    await inputs[1].setValue("REF-1");
    const cta = w.findAll("button").find((b) => b.text().includes("adminSettleCta"));
    await cta.trigger("click");
    await flushPromises();
    expect(api.post).toHaveBeenCalledWith(
      "/admin/wallet/settle-commission/",
      expect.objectContaining({ tenant_id: 12, reference: "REF-1" }),
    );
    expect(api.post.mock.calls[0][1]).not.toHaveProperty("amount");
    expect(w.emitted("settled")).toBeTruthy();
  });
});
