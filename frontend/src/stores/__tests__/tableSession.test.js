/**
 * P3 table-session store + waiter offline-queue hardening.
 * Wallet never queues; full queue refuses instead of dropping oldest;
 * session ops keep staff-identity binding.
 */
import { describe, it, expect, vi, beforeEach } from "vitest";
import { setActivePinia, createPinia } from "pinia";
import { useTableSessionStore, nextSessionAction } from "../tableSession";
import { useWaiterStore } from "../waiter";

vi.mock("../../lib/api", () => ({
  default: { get: vi.fn(), patch: vi.fn(), post: vi.fn() },
}));
vi.mock("../../lib/idempotency", () => ({
  newIdempotencyKey: vi.fn(() => "test-key"),
}));
import api from "../../lib/api";

const localStorageMock = (() => {
  let store = {};
  return {
    getItem: vi.fn((k) => store[k] ?? null),
    setItem: vi.fn((k, v) => { store[k] = String(v); }),
    removeItem: vi.fn((k) => { delete store[k]; }),
    clear: vi.fn(() => { store = {}; }),
  };
})();
Object.defineProperty(globalThis, "localStorage", {
  value: localStorageMock, writable: true,
});

describe("tableSession store", () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    vi.clearAllMocks();
    localStorageMock.clear();
  });

  it("lifecycle next actions", () => {
    expect(nextSessionAction("empty")).toBe("open");
    expect(nextSessionAction("dining")).toBe("ask-bill");
    expect(nextSessionAction("billing")).toBe("pay");
    expect(nextSessionAction("paid")).toBe("clean");
    expect(nextSessionAction("dirty")).toBe("clean");
    expect(nextSessionAction("closed")).toBeNull();
  });

  it("fetchFloor + pendingRounds + balance", async () => {
    const store = useTableSessionStore();
    api.get.mockResolvedValueOnce({
      data: [{ slug: "t7", floor_state: "dining" }, { slug: "t8", floor_state: "empty" }],
    });
    await store.fetchFloor();
    expect(store.liveTables).toHaveLength(1);
    store.session = {
      bill: { balance: "45.00" },
      rounds: [
        { confirm_state: "pending_confirm" },
        { confirm_state: "confirmed" },
      ],
    };
    expect(store.pendingRounds).toHaveLength(1);
    expect(store.balance).toBe("45.00");
  });

  it("pay sends split + idempotency key, surfaces error code", async () => {
    const store = useTableSessionStore();
    api.post.mockResolvedValueOnce({ data: { id: 3, status: "paid" } });
    const ok = await store.pay(3, { method: "cash", splitMode: "equal", shares: 2 });
    expect(ok.errorCode).toBeNull();
    expect(api.post).toHaveBeenCalledWith("/staff/table-sessions/3/pay/", {
      method: "cash", split_mode: "equal", split_key: "",
      idempotency_key: "test-key", shares: 2,
    });
    api.post.mockRejectedValueOnce({ response: { data: { code: "overpay" } } });
    const bad = await store.pay(3, { method: "cash", amount: "999" });
    expect(bad.errorCode).toBe("overpay");
  });
});

describe("waiter offline queue hardening (P3)", () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    vi.clearAllMocks();
    localStorageMock.clear();
  });

  it("wallet session op is never queued", () => {
    const waiter = useWaiterStore();
    waiter.staffId = 7;
    expect(waiter.enqueueSessionOp({ action: "pay", method: "wallet", sessionId: 1 })).toBe(false);
    expect(waiter.offlineQueue).toHaveLength(0);
  });

  it("cash session op queues with staff identity", () => {
    const waiter = useWaiterStore();
    waiter.staffId = 7;
    expect(waiter.enqueueSessionOp({
      action: "pay", method: "cash", sessionId: 1, body: { method: "cash" },
    })).toBe(true);
    expect(waiter.offlineQueue[0]).toMatchObject({
      kind: "session", sessionId: 1, staffId: 7,
    });
  });

  it("full queue refuses new ops and drops nothing", () => {
    const waiter = useWaiterStore();
    waiter.staffId = 7;
    waiter.offlineQueue = Array.from({ length: 50 }, (_, i) => ({
      orderId: i, newStatus: "confirmed", queuedAt: Date.now(),
      idempotency_key: `k${i}`, staffId: 7,
    }));
    expect(waiter._enqueue(999, "confirmed")).toBe(false);
    expect(waiter.enqueueSessionOp({ action: "clean", sessionId: 1 })).toBe(false);
    expect(waiter.offlineQueue).toHaveLength(50);
    expect(waiter.offlineQueue[0].orderId).toBe(0);
    expect(waiter.queueFull).toBe(true);
  });

  it("flush posts session ops to their endpoint", async () => {
    const waiter = useWaiterStore();
    waiter.staffId = 7;
    waiter.enqueueSessionOp({ action: "clean", sessionId: 5 });
    api.post.mockResolvedValueOnce({ data: {} });
    await waiter.flushQueue();
    expect(api.post).toHaveBeenCalledWith(
      "/staff/table-sessions/5/clean/",
      expect.objectContaining({ idempotency_key: "test-key" })
    );
    expect(waiter.offlineQueue).toHaveLength(0);
  });
});

describe("waiter offline queue survival (P3 harden)", () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    vi.clearAllMocks();
    localStorageMock.clear();
  });
  it("queued session cash op survives reload (no newStatus filter drop)", () => {
    localStorageMock.setItem("kepoli.waiterQueue.v1", JSON.stringify([
      { kind: "session", action: "pay", sessionId: 9, orderId: null,
        body: { method: "cash" }, queuedAt: Date.now() - 9 * 3600 * 1000,
        idempotency_key: "cash-1", staffId: 7 },
    ]));
    const waiter = useWaiterStore();
    expect(waiter.offlineQueue).toHaveLength(1);
    expect(waiter.offlineQueue[0].action).toBe("pay");
  });
  it("dedups double-tap clean and wallet-in-body never queues", () => {
    const waiter = useWaiterStore();
    waiter.staffId = 7;
    expect(waiter.enqueueSessionOp({ action: "clean", sessionId: 5 })).toBe(true);
    expect(waiter.enqueueSessionOp({ action: "clean", sessionId: 5 })).toBe(true);
    expect(waiter.offlineQueue).toHaveLength(1);
    expect(waiter.enqueueSessionOp({
      action: "pay", sessionId: 5, body: { method: "wallet" },
    })).toBe(false);
  });
  it("offline cash pay queues with idempotency key", async () => {
    const waiter = useWaiterStore();
    waiter.staffId = 7;
    const store = useTableSessionStore();
    const orig = Object.getOwnPropertyDescriptor(globalThis, "navigator");
    Object.defineProperty(globalThis, "navigator", {
      value: { onLine: false }, configurable: true,
    });
    try {
      const out = await store.pay(5, { method: "cash", amount: "30.00" });
      expect(out.queued).toBe(true);
      expect(waiter.offlineQueue[0]).toMatchObject({
        kind: "session", action: "pay", sessionId: 5,
      });
    } finally {
      if (orig) Object.defineProperty(globalThis, "navigator", orig);
    }
  });
});
