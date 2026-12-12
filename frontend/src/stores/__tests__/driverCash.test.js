/**
 * Unit tests for useDriverCashStore (Wave D-A D5): cash-held fetch
 * normalization, cap/aged getters, graceful 404 (backend not landed yet),
 * hand-in initiation with a stable idempotency key across retries.
 */
import { describe, it, expect, vi, beforeEach } from "vitest";
import { setActivePinia, createPinia } from "pinia";

vi.mock("../../lib/api", () => ({
  default: { get: vi.fn(), post: vi.fn(), patch: vi.fn() },
}));
import api from "../../lib/api";

let _keySeq = 0;
vi.mock("../../lib/idempotency", () => ({
  newIdempotencyKey: vi.fn(() => `cash-key-${++_keySeq}`),
}));

import { useDriverCashStore, normalizeCashHeld } from "../driverCash";

const httpError = (status, data = {}) =>
  Object.assign(new Error(`HTTP ${status}`), { response: { status, data } });

describe("useDriverCashStore", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    _keySeq = 0;
    setActivePinia(createPinia());
  });

  it("fetches and normalizes cash-held with cap, deadline and aged", async () => {
    api.get.mockResolvedValueOnce({
      data: {
        cash_held: "640.00",
        cash_cap: "1000.00",
        cash_at_cap: false,
        cash_overdue: false,
        cash_deadline: "end_of_day",
        cash_oldest_outstanding_at: new Date(Date.now() - 5 * 3600000).toISOString(),
        cash_oldest_age_hours: 5.4,
        cash_pending_handin_total: "0.00",
        cash_by_tenant: [{ tenant_id: 7, cash_held: "640.00", pending_handin: "0.00" }],
        handins: [],
        pending: [],
      },
    });
    const store = useDriverCashStore();
    await store.fetchCashHeld();
    expect(api.get).toHaveBeenCalledWith("/driver/cash-handin/");
    expect(store.cashHeld).toBe(640);
    expect(store.cap).toBe(1000);
    expect(store.hasCash).toBe(true);
    expect(store.overCap).toBe(false);
    expect(store.capRatio).toBeCloseTo(0.64);
    expect(store.agedHours).toBe(5);
    expect(store.unavailable).toBe(false);
    expect(store.deadline).toBe("end_of_day");
    expect(store.byTenant).toHaveLength(1);
    expect(store.pendingHandIn).toBeNull();
  });

  it("applyCashPayload consumes the status/jobs/earnings cash block without clearing a known hand-in", () => {
    const store = useDriverCashStore();
    store._apply(normalizeCashHeld({
      cash_held: "640", cash_cap: "1000",
      pending: [{ id: 12, amount: "640.00", code: "483920", status: "pending" }],
    }));
    expect(store.pendingHandIn.code).toBe("483920");
    // Jobs poll payload: cash block only, no pending list.
    store.applyCashPayload({
      cash_held: "640.00", cash_cap: "1000.00", cash_at_cap: false,
      cash_overdue: true, cash_deadline: "end_of_day",
      cash_oldest_outstanding_at: null, cash_oldest_age_hours: 30,
      cash_pending_handin_total: "640.00", cash_by_tenant: [],
    });
    expect(store.cashHeld).toBe(640);
    expect(store.overdue).toBe(true);
    expect(store.agedHours).toBe(30);
    expect(store.pendingHandIn.code).toBe("483920"); // not cleared
    expect(store.applyCashPayload({ unrelated: true })).toBeNull();
  });

  it("defaults the cap to 1000 MAD and flags over-cap", () => {
    const normalized = normalizeCashHeld({ cash_held: 1200 });
    expect(normalized.cap).toBe(1000);
    const store = useDriverCashStore();
    store._apply(normalized);
    expect(store.overCap).toBe(true);
    expect(store.capRatio).toBe(1);
  });

  it("degrades gracefully on 404 (backend half not landed)", async () => {
    api.get.mockRejectedValueOnce(httpError(404));
    const store = useDriverCashStore();
    const result = await store.fetchCashHeld();
    expect(result).toBeNull();
    expect(store.unavailable).toBe(true);
    expect(store.cashHeld).toBeNull(); // unknown, not a fake zero
    expect(store.loadError).toBe(false);
  });

  it("keeps last-known figures on a transient fetch failure", async () => {
    const store = useDriverCashStore();
    store._apply(normalizeCashHeld({ cash_held: "300", cap: 1000 }));
    api.get.mockRejectedValueOnce(new Error("Network Error"));
    await store.fetchCashHeld();
    expect(store.cashHeld).toBe(300);
    expect(store.loadError).toBe(true);
  });

  it("initiates a partial hand-in and stores the pending code", async () => {
    const store = useDriverCashStore();
    store._apply(normalizeCashHeld({ cash_held: "640", cap: 1000 }));
    api.post.mockResolvedValueOnce({
      data: {
        handin: { id: 12, amount: "400.00", code: "483920", status: "pending" },
        duplicate: false, cash_held: "640.00", cash_cap: "1000.00",
        cash_pending_handin_total: "400.00",
      },
    });
    const pending = await store.initiateHandIn(400);
    expect(api.post).toHaveBeenCalledWith("/driver/cash-handin/", {
      amount: "400.00",
      idempotency_key: "cash-key-1",
    });
    expect(pending.code).toBe("483920");
    expect(store.pendingHandIn.id).toBe(12);
  });

  it("reuses the idempotency key when retrying the same hand-in amount", async () => {
    const store = useDriverCashStore();
    store._apply(normalizeCashHeld({ cash_held: "640", cap: 1000 }));
    api.post.mockRejectedValueOnce(new Error("Network Error"));
    expect(await store.initiateHandIn(400)).toBeNull();
    api.post.mockResolvedValueOnce({
      data: {
        handin: { id: 12, amount: "400.00", code: "483920", status: "pending" },
        duplicate: true, cash_held: "640.00", cash_cap: "1000.00",
      },
    });
    await store.initiateHandIn(400);
    expect(api.post.mock.calls[0][1].idempotency_key).toBe("cash-key-1");
    expect(api.post.mock.calls[1][1].idempotency_key).toBe("cash-key-1");
  });

  it("rejects amounts above the cash held without calling the API", async () => {
    const store = useDriverCashStore();
    store._apply(normalizeCashHeld({ cash_held: "100", cap: 1000 }));
    expect(await store.initiateHandIn(150)).toBeNull();
    expect(store.handInError).toBe("exceeds_held");
    expect(api.post).not.toHaveBeenCalled();
  });

  it("surfaces hand-in 404 as unavailable", async () => {
    const store = useDriverCashStore();
    store._apply(normalizeCashHeld({ cash_held: "100", cap: 1000 }));
    api.post.mockRejectedValueOnce(httpError(404));
    expect(await store.initiateHandIn(100)).toBeNull();
    expect(store.unavailable).toBe(true);
    expect(store.handInError).toBe("unavailable");
  });
  it("cancels a pending hand-in via the BE cancel endpoint", async () => {
    const store = useDriverCashStore();
    store._apply(normalizeCashHeld({
      cash_held: "640", cash_cap: 1000,
      pending: [{ id: 12, amount: "640.00", code: "483920", status: "pending" }],
    }));
    api.post.mockResolvedValueOnce({ data: { handin: { id: 12, status: "cancelled" } } });
    api.get.mockResolvedValueOnce({
      data: { cash_held: "640.00", cash_cap: "1000.00", pending: [], handins: [] },
    });
    expect(await store.cancelHandIn()).toBe(true);
    expect(api.post).toHaveBeenCalledWith("/driver/cash-handin/12/cancel/", {});
    expect(store.pendingHandIn).toBeNull();
  });
  it("attributes the hand-in to the single tenant in by_tenant", async () => {
    const store = useDriverCashStore();
    store._apply(normalizeCashHeld({
      cash_held: "640", cash_cap: 1000,
      cash_by_tenant: [{ tenant_id: 7, cash_held: "640.00", pending_handin: "0.00" }],
      pending: [],
    }));
    api.post.mockResolvedValueOnce({
      data: {
        handin: { id: 9, amount: "640.00", code: "111222", status: "pending", tenant_id: 7 },
        duplicate: false, cash_held: "640.00", cash_cap: "1000.00",
      },
    });
    await store.initiateHandIn(640);
    expect(api.post).toHaveBeenCalledWith("/driver/cash-handin/", {
      amount: "640.00",
      idempotency_key: "cash-key-1",
      tenant_id: 7,
    });
  });
});
