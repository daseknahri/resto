/**
 * Unit tests for useWaiterStore
 *
 * Covers: fetchOrders, advanceStatus (optimistic update, revert on failure,
 * offline queue), flushQueue (success, transient retry, permanent-drop, 409
 * conflict-refetch), localStorage persistence, and connectivity helpers.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { setActivePinia, createPinia } from "pinia";
import { useWaiterStore } from "../waiter";

// ── api mock ──────────────────────────────────────────────────────────────────
vi.mock("../../lib/api", () => ({
  default: {
    get: vi.fn(),
    patch: vi.fn(),
    post: vi.fn(),
  },
}));
import api from "../../lib/api";

// ── idempotency mock ──────────────────────────────────────────────────────────
vi.mock("../../lib/idempotency", () => ({
  newIdempotencyKey: vi.fn(() => "test-idem-key-" + Math.random().toString(36).slice(2)),
}));

// ── localStorage mock ─────────────────────────────────────────────────────────
const localStorageMock = (() => {
  let store = {};
  return {
    getItem: vi.fn((key) => store[key] ?? null),
    setItem: vi.fn((key, value) => { store[key] = String(value); }),
    removeItem: vi.fn((key) => { delete store[key]; }),
    clear: vi.fn(() => { store = {}; }),
    _getStore: () => store,
  };
})();
Object.defineProperty(globalThis, "localStorage", { value: localStorageMock, writable: true });

// ── helpers ───────────────────────────────────────────────────────────────────
const makeOrder = (id, status = "pending") => ({
  id,
  order_number: `ORD00${id}`,
  status,
  fulfillment_type: "table",
  table_label: `Table ${id}`,
  items: [],
  total: "10.00",
  currency: "MAD",
  created_at: new Date().toISOString(),
  updated_at: new Date().toISOString(),
});

// ── tests ─────────────────────────────────────────────────────────────────────
describe("useWaiterStore", () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    vi.clearAllMocks();
    localStorageMock.clear();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  // ── fetchOrders ─────────────────────────────────────────────────────────────

  it("fetchOrders populates orders from results", async () => {
    const orders = [makeOrder(1), makeOrder(2, "confirmed")];
    api.get.mockResolvedValueOnce({ data: { results: orders, count: 2 } });

    const store = useWaiterStore();
    await store.fetchOrders();

    expect(store.orders).toHaveLength(2);
    expect(store.orders[0].order_number).toBe("ORD001");
  });

  it("fetchOrders sets loading to false after success", async () => {
    api.get.mockResolvedValueOnce({ data: { results: [], count: 0 } });
    const store = useWaiterStore();
    await store.fetchOrders();
    expect(store.loading).toBe(false);
  });

  it("fetchOrders sets error on failure (non-silent)", async () => {
    api.get.mockRejectedValueOnce(new Error("Network error"));
    const store = useWaiterStore();
    await store.fetchOrders();
    expect(store.error).toBeTruthy();
    expect(store.loading).toBe(false);
  });

  // A silent background poll that fails while there is ALREADY a good board to
  // show must stay quiet — a transient hiccup must not wipe a populated list
  // over an error banner. (The empty-board / prior-error cases are covered by
  // the regression tests below, where a silent failure now DOES surface.)
  it("fetchOrders silent failure stays quiet when orders are already populated", async () => {
    // Seed a populated board first.
    api.get.mockResolvedValueOnce({ data: { results: [makeOrder(1)], count: 1 } });
    const store = useWaiterStore();
    await store.fetchOrders();
    expect(store.orders).toHaveLength(1);

    // Now a silent poll fails — the good board and null error must be preserved.
    api.get.mockRejectedValueOnce(new Error("Network error"));
    await store.fetchOrders({ silent: true });

    expect(store.error).toBeNull();
    expect(store.orders).toHaveLength(1); // good board preserved
  });

  // lastSyncAt drives the kitchen "board not updating" staleness alarm. It must
  // be stamped on every SUCCESSFUL fetch (silent or not) and left UNTOUCHED on a
  // silent poll failure, so the board's staleness age keeps growing during an
  // outage instead of resetting to "fresh".
  it("fetchOrders stamps lastSyncAt on a successful fetch", async () => {
    api.get.mockResolvedValueOnce({ data: { results: [makeOrder(1)], count: 1 } });
    const store = useWaiterStore();
    expect(store.lastSyncAt).toBeNull();

    await store.fetchOrders();

    expect(store.lastSyncAt).not.toBeNull();
    expect(Number.isNaN(new Date(store.lastSyncAt).getTime())).toBe(false);
  });

  it("fetchOrders does NOT update lastSyncAt when a silent poll fails", async () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-08-04T10:00:00.000Z"));

    // First: a successful sync stamps lastSyncAt AND leaves a populated board, so
    // the later silent failure stays quiet (see the populated-board semantics).
    api.get.mockResolvedValueOnce({ data: { results: [makeOrder(1)], count: 1 } });
    const store = useWaiterStore();
    await store.fetchOrders();
    const stamped = store.lastSyncAt;
    expect(stamped).toBe("2026-08-04T10:00:00.000Z");

    // Two minutes later a silent poll fails — lastSyncAt must stay put (had the
    // failure path stamped it, this would read 10:02 and the assertion would fail).
    vi.setSystemTime(new Date("2026-08-04T10:02:00.000Z"));
    api.get.mockRejectedValueOnce(new Error("server hiccup"));
    await store.fetchOrders({ silent: true });

    expect(store.lastSyncAt).toBe(stamped); // unchanged despite 2 min passing
    expect(store.error).toBeNull();          // populated board → error still swallowed
  });

  // ── fetchOrders — failed-retry regression (false "All caught up") ───────────
  // The KDS error-banner Retry button re-polls SILENTLY (doPoll →
  // fetchOrders({ silent: true })). Before the fix, fetchOrders optimistically
  // cleared error at the top but only re-set it `if (!silent)`, so a silent
  // retry that ALSO failed swallowed the error: waiter.error stayed null and
  // waiter.orders stayed [] → the UI showed a false "All caught up" empty state
  // instead of the error. A silent poll that fails with nothing good to show
  // (orders empty) or after a prior error must now surface the error.

  it("silent retry that fails while orders are empty surfaces the error (regression)", async () => {
    api.get.mockRejectedValueOnce(new Error("Network error"));
    const store = useWaiterStore();

    // A silent poll fails on a cold store (orders empty) — must surface, not
    // fall through to a false "All caught up".
    await store.fetchOrders({ silent: true });

    expect(store.error).toBeTruthy();
    expect(store.orders).toHaveLength(0);
  });

  it("silent retry that fails after a prior surfaced error keeps the error (regression)", async () => {
    const store = useWaiterStore();

    // 1) Initial non-silent load fails → error banner shows.
    api.get.mockRejectedValueOnce(new Error("boom"));
    await store.fetchOrders();
    expect(store.error).toBeTruthy();
    const firstError = store.error;

    // 2) Staff taps Retry → doPoll re-polls SILENTLY → this retry ALSO fails.
    //    error must NOT be swallowed by the optimistic top-of-fetch clear.
    api.get.mockRejectedValueOnce(new Error("still down"));
    await store.fetchOrders({ silent: true });

    expect(store.error).toBeTruthy();   // was null forever before the fix
    expect(store.error).toBe(firstError);
    expect(store.orders).toHaveLength(0); // no false "All caught up"
  });

  it("silent poll that fails while orders are populated preserves the good board", async () => {
    // Seed a good board.
    api.get.mockResolvedValueOnce({ data: { results: [makeOrder(1), makeOrder(2)], count: 2 } });
    const store = useWaiterStore();
    await store.fetchOrders();
    expect(store.orders).toHaveLength(2);
    expect(store.error).toBeNull();

    // A transient silent background poll fails — keep the board, stay quiet.
    api.get.mockRejectedValueOnce(new Error("transient"));
    await store.fetchOrders({ silent: true });

    expect(store.orders).toHaveLength(2); // preserved
    expect(store.error).toBeNull();       // no error banner over a good board
  });

  it("a successful fetch clears a prior error and populates orders", async () => {
    const store = useWaiterStore();

    // Prior failed load leaves an error and an empty board.
    api.get.mockRejectedValueOnce(new Error("down"));
    await store.fetchOrders();
    expect(store.error).toBeTruthy();

    // Recovery: the next fetch succeeds → error cleared, orders populated.
    api.get.mockResolvedValueOnce({ data: { results: [makeOrder(1)], count: 1 } });
    await store.fetchOrders({ silent: true });

    expect(store.error).toBeNull();
    expect(store.orders).toHaveLength(1);
  });

  // ── advanceStatus — optimistic ─────────────────────────────────────────────

  it("advanceStatus immediately changes status optimistically", async () => {
    api.get.mockResolvedValueOnce({ data: { results: [makeOrder(1, "pending")], count: 1 } });
    api.patch.mockResolvedValueOnce({ data: {} });

    const store = useWaiterStore();
    await store.fetchOrders();

    // Don't await — just kick it off and check immediate state
    const promise = store.advanceStatus(1);
    expect(store.orders[0].status).toBe("confirmed"); // optimistic
    await promise;
    expect(store.orders[0].status).toBe("confirmed"); // still confirmed after success
  });

  it("advanceStatus sends idempotency_key in the PATCH body", async () => {
    api.get.mockResolvedValueOnce({ data: { results: [makeOrder(1, "pending")], count: 1 } });
    api.patch.mockResolvedValueOnce({ data: {} });

    const store = useWaiterStore();
    await store.fetchOrders();
    await store.advanceStatus(1);

    expect(api.patch).toHaveBeenCalledWith(
      "/owner/orders/1/status/",
      expect.objectContaining({ status: "confirmed", idempotency_key: expect.any(String) })
    );
  });

  it("advanceStatus reverts status on API failure", async () => {
    api.get.mockResolvedValueOnce({ data: { results: [makeOrder(1, "pending")], count: 1 } });
    api.patch.mockRejectedValueOnce(new Error("500"));

    const store = useWaiterStore();
    await store.fetchOrders();
    await store.advanceStatus(1);

    expect(store.orders[0].status).toBe("pending"); // reverted
  });

  it("advanceStatus queues entry on API failure", async () => {
    api.get.mockResolvedValueOnce({ data: { results: [makeOrder(1, "pending")], count: 1 } });
    api.patch.mockRejectedValueOnce(new Error("500"));

    const store = useWaiterStore();
    await store.fetchOrders();
    await store.advanceStatus(1);

    expect(store.offlineQueue).toHaveLength(1);
    expect(store.offlineQueue[0].orderId).toBe(1);
    expect(store.offlineQueue[0].newStatus).toBe("confirmed");
    expect(store.offlineQueue[0].idempotency_key).toEqual(expect.any(String));
  });

  it("advanceStatus removes completed order from list on success", async () => {
    // Pickup order: ready → completed (picked up) removes it from the active list.
    api.get.mockResolvedValueOnce({ data: { results: [{ ...makeOrder(1, "ready"), fulfillment_type: "pickup" }], count: 1 } });
    api.patch.mockResolvedValueOnce({ data: {} });

    const store = useWaiterStore();
    await store.fetchOrders();
    await store.advanceStatus(1);

    expect(store.orders).toHaveLength(0); // completed → removed
  });

  it("advanceStatus is a no-op for unknown order id", async () => {
    api.get.mockResolvedValueOnce({ data: { results: [makeOrder(1)], count: 1 } });
    const store = useWaiterStore();
    await store.fetchOrders();
    await store.advanceStatus(999); // no-op
    expect(api.patch).not.toHaveBeenCalled();
  });

  // ── offline queue ──────────────────────────────────────────────────────────

  it("advanceStatus enqueues when offline", async () => {
    api.get.mockResolvedValueOnce({ data: { results: [makeOrder(1, "pending")], count: 1 } });

    const store = useWaiterStore();
    await store.fetchOrders();
    store.isOnline = false;

    await store.advanceStatus(1);

    expect(api.patch).not.toHaveBeenCalled();
    expect(store.offlineQueue).toHaveLength(1);
    // Status should still be optimistically updated even offline
    expect(store.orders[0].status).toBe("confirmed");
  });

  // Regression: offline advance must return a TRUTHY "queued" sentinel (not
  // undefined/false) so callers' `if (!ok) toast('updateFailed','error')` does
  // NOT fire a false-negative error on the working offline queue.
  it("advanceStatus returns a truthy queued sentinel when offline (no false error)", async () => {
    api.get.mockResolvedValueOnce({ data: { results: [makeOrder(1, "pending")], count: 1 } });

    const store = useWaiterStore();
    await store.fetchOrders();
    store.isOnline = false;

    const result = await store.advanceStatus(1);

    // Truthy sentinel — distinguishable from an online success (`true`) but
    // still passes the caller's `if (!ok)` check without erroring.
    expect(result).toBeTruthy();
    expect(result).toEqual({ queued: true });
    expect(result).not.toBe(false);
    expect(result).not.toBeUndefined();
    // Caller-level guard: `if (!ok)` must be false → no "update failed" toast.
    expect(!result).toBe(false);

    // Still optimistically applied + queued, and no error state on the store.
    expect(store.offlineQueue).toHaveLength(1);
    expect(store.orders[0].status).toBe("confirmed");
    expect(store.error).toBeNull();
    expect(api.patch).not.toHaveBeenCalled();
  });

  it("_enqueue deduplicates by orderId (newest wins, reuses idempotency key)", () => {
    const store = useWaiterStore();
    store._enqueue(1, "confirmed");
    const firstKey = store.offlineQueue[0].idempotency_key;

    store._enqueue(1, "preparing"); // override status for same order

    expect(store.offlineQueue).toHaveLength(1);
    expect(store.offlineQueue[0].newStatus).toBe("preparing");
    // The idempotency key is preserved from the first enqueue for the same order
    expect(store.offlineQueue[0].idempotency_key).toBe(firstKey);
  });

  // ── localStorage persistence ───────────────────────────────────────────────

  it("_enqueue persists queue to localStorage", () => {
    const store = useWaiterStore();
    store._enqueue(1, "confirmed");

    expect(localStorageMock.setItem).toHaveBeenCalledWith(
      "kepoli.waiterQueue.v1",
      expect.stringContaining('"orderId":1')
    );
  });

  it("queue is rehydrated from localStorage on store init", () => {
    // Pre-populate localStorage with a serialized queue entry
    const savedQueue = [{ orderId: 42, newStatus: "confirmed", queuedAt: Date.now(), idempotency_key: "saved-key" }];
    localStorageMock.getItem.mockReturnValueOnce(JSON.stringify(savedQueue));

    // Re-create the store (new Pinia so state() runs fresh)
    setActivePinia(createPinia());
    const store = useWaiterStore();

    expect(store.offlineQueue).toHaveLength(1);
    expect(store.offlineQueue[0].orderId).toBe(42);
    expect(store.offlineQueue[0].idempotency_key).toBe("saved-key");
  });

  it("queue rehydration is safe against corrupt JSON", () => {
    localStorageMock.getItem.mockReturnValueOnce("NOT_JSON{{{");
    setActivePinia(createPinia());
    const store = useWaiterStore();
    expect(store.offlineQueue).toHaveLength(0);
  });

  it("queue cap: drops oldest entries when exceeding QUEUE_MAX_SIZE", () => {
    const store = useWaiterStore();
    // Enqueue 52 distinct order IDs (cap is 50)
    for (let i = 1; i <= 52; i++) {
      // Directly manipulate to bypass dedup logic for different orderIds
      store.offlineQueue.push({ orderId: i, newStatus: "confirmed", queuedAt: Date.now(), idempotency_key: `key-${i}` });
    }
    // Now call _persistQueue via _enqueue for orderId 100 (triggering cap check)
    store._enqueue(100, "preparing");
    // Queue should be trimmed to 50
    expect(store.offlineQueue.length).toBeLessThanOrEqual(50);
  });

  // ── flushQueue ─────────────────────────────────────────────────────────────

  it("flushQueue sends queued updates with idempotency_key and clears the queue", async () => {
    api.patch.mockResolvedValue({ data: {} });

    const store = useWaiterStore();
    store.orders = [makeOrder(1, "pending")];
    store._enqueue(1, "confirmed");
    const savedKey = store.offlineQueue[0].idempotency_key;

    await store.flushQueue();

    expect(api.patch).toHaveBeenCalledWith(
      "/owner/orders/1/status/",
      { status: "confirmed", idempotency_key: savedKey }
    );
    expect(store.offlineQueue).toHaveLength(0);
  });

  it("flushQueue re-queues entries on transient errors (5xx)", async () => {
    vi.useFakeTimers();
    const err = Object.assign(new Error("503"), { response: { status: 503 } });
    api.patch.mockRejectedValueOnce(err);

    const store = useWaiterStore();
    store.orders = [makeOrder(1, "pending")];
    store._enqueue(1, "confirmed");

    await store.flushQueue();

    expect(store.offlineQueue).toHaveLength(1); // re-queued for retry
  });

  it("flushQueue permanently drops entry on 400 and calls onPermError", async () => {
    const err = Object.assign(new Error("400"), { response: { status: 400 } });
    api.patch.mockRejectedValueOnce(err);

    const onPermError = vi.fn();
    const store = useWaiterStore();
    store.orders = [makeOrder(1, "pending")];
    store._enqueue(1, "confirmed");

    await store.flushQueue({ onPermError });

    expect(store.offlineQueue).toHaveLength(0); // dropped, not re-queued
    expect(onPermError).toHaveBeenCalledOnce();
  });

  it("flushQueue permanently drops entry on 409, calls onPermError, and refetches orders", async () => {
    const err = Object.assign(new Error("409 conflict"), { response: { status: 409 } });
    api.patch.mockRejectedValueOnce(err);
    api.get.mockResolvedValue({ data: { results: [], count: 0 } });

    const onPermError = vi.fn();
    const onConflict = vi.fn();
    const store = useWaiterStore();
    store.orders = [makeOrder(1, "pending")];
    store.isOnline = true;
    store._enqueue(1, "confirmed");

    await store.flushQueue({ onPermError, onConflict });

    // Should have refetched to self-heal (fetchOrders({ silent: true }) → GET /staff/orders/ with no params)
    expect(api.get).toHaveBeenCalledWith("/staff/orders/");
    expect(onConflict).toHaveBeenCalledOnce();
    expect(onPermError).toHaveBeenCalledOnce();
    expect(store.offlineQueue).toHaveLength(0);
  });

  // ── staff identity binding (hardening loop 17 Dec) ─────────────────────
  // Shared tablet + PIN quick-switch: a queued op must only flush under
  // the staff member who queued it (driver queue P1-8 precedent).

  it("queued op is stamped and held under another staff member, flushes for its owner", async () => {
    api.patch.mockResolvedValue({ data: {} });
    const store = useWaiterStore();
    store.setStaffId(11);
    store.orders = [makeOrder(1, "pending")];
    store._enqueue(1, "confirmed");
    expect(store.offlineQueue[0].staffId).toBe("11");

    // PIN switch to waiter B: A's op must not replay under B.
    store.setStaffId(22);
    await store.flushQueue();
    expect(api.patch).not.toHaveBeenCalled();
    expect(store.offlineQueue).toHaveLength(1);
    expect(store.foreignEntries).toHaveLength(1);
    expect(store.queueLength).toBe(1);

    // A signs back in: the held op flushes with its original key.
    store.setStaffId(11); // identity arrival auto-flushes held own ops
    await vi.waitFor(() => expect(store.offlineQueue).toHaveLength(0));
    expect(api.patch).toHaveBeenCalledTimes(1);
  });

  it("stamped op is held while identity is unknown (session not loaded)", async () => {
    api.patch.mockResolvedValue({ data: {} });
    const store = useWaiterStore();
    store.setStaffId(11);
    store._enqueue(1, "confirmed");
    store.setStaffId(null);
    await store.flushQueue();
    expect(api.patch).not.toHaveBeenCalled();
    expect(store.offlineQueue).toHaveLength(1);
  });

  it("enqueue by another member neither deletes nor reuses the foreign op", async () => {
    const store = useWaiterStore();
    store.setStaffId(11);
    store._enqueue(1, "confirmed");
    const foreignKey = store.offlineQueue[0].idempotency_key;

    store.setStaffId(22);
    store._enqueue(1, "preparing");
    expect(store.offlineQueue).toHaveLength(2);
    const foreign = store.offlineQueue.find((e) => e.staffId === "11");
    const own = store.offlineQueue.find((e) => e.staffId === "22");
    expect(foreign.newStatus).toBe("confirmed");
    expect(foreign.idempotency_key).toBe(foreignKey);
    expect(own.newStatus).toBe("preparing");
    expect(own.idempotency_key).not.toBe(foreignKey);
  });

  it("flushQueue does nothing when queue is empty", async () => {
    const store = useWaiterStore();
    await store.flushQueue();
    expect(api.patch).not.toHaveBeenCalled();
  });

  it("flushQueue schedules exponential backoff retry on transient error", async () => {
    vi.useFakeTimers();
    const err = Object.assign(new Error("503"), { response: { status: 503 } });
    api.patch.mockRejectedValue(err);

    const store = useWaiterStore();
    store.isOnline = true;
    store.orders = [makeOrder(1, "pending")];
    store._enqueue(1, "confirmed");

    await store.flushQueue();

    // Should have scheduled a timer for retry
    expect(store._flushDelay).toBeGreaterThan(1000); // backoff doubled
    expect(store._flushTimer).not.toBeNull();
  });

  // ── R10-07: clock-in 409 vs true sync conflict ───────────────────────────
  // A 409 with code not_clocked_in means the waiter is off-shift: the queued
  // op is KEPT for retry after clock-in and the page is told to say "clock in
  // first" — it must NOT be dropped as a sync conflict. A bare 409 (no code)
  // is still a genuine conflict: dropped + refetch, as before.

  const notClockedInErr = () =>
    Object.assign(new Error("409 not clocked in"), {
      response: {
        status: 409,
        data: { detail: "You are not clocked in. Clock in before handling orders.", code: "not_clocked_in" },
      },
    });

  it("flushQueue keeps a 409 not_clocked_in op and calls onClockInRequired", async () => {
    api.patch.mockRejectedValueOnce(notClockedInErr());

    const onClockInRequired = vi.fn();
    const onPermError = vi.fn();
    const onConflict = vi.fn();
    const store = useWaiterStore();
    store.orders = [makeOrder(1, "pending")];
    store._enqueue(1, "confirmed");

    await store.flushQueue({ onPermError, onConflict, onClockInRequired });

    expect(store.offlineQueue).toHaveLength(1); // kept, not dropped
    expect(store.offlineQueue[0].orderId).toBe(1);
    expect(onClockInRequired).toHaveBeenCalledOnce();
    expect(onPermError).not.toHaveBeenCalled();
    expect(onConflict).not.toHaveBeenCalled();
    expect(api.get).not.toHaveBeenCalled(); // no conflict refetch
    expect(store._flushTimer).toBeNull(); // no backoff retry scheduled
    expect(store._flushDelay).toBe(1000); // backoff untouched
  });

  it("flushQueue keeps not-yet-attempted ops after a clock-in 409", async () => {
    api.patch.mockRejectedValueOnce(notClockedInErr());

    const onClockInRequired = vi.fn();
    const store = useWaiterStore();
    store.orders = [makeOrder(1, "pending"), makeOrder(2, "pending")];
    store._enqueue(1, "confirmed");
    store._enqueue(2, "confirmed");

    await store.flushQueue({ onClockInRequired });

    expect(api.patch).toHaveBeenCalledTimes(1); // stopped at the first 409
    expect(store.offlineQueue).toHaveLength(2); // both kept, original order
    expect(store.offlineQueue.map((e) => e.orderId)).toEqual([1, 2]);
    expect(onClockInRequired).toHaveBeenCalledOnce();
  });

  it("flushQueue still drops a bare 409 (no code) as a sync conflict", async () => {
    const err = Object.assign(new Error("409 conflict"), { response: { status: 409 } });
    api.patch.mockRejectedValueOnce(err);
    api.get.mockResolvedValue({ data: { results: [], count: 0 } });

    const onClockInRequired = vi.fn();
    const onConflict = vi.fn();
    const store = useWaiterStore();
    store.orders = [makeOrder(1, "pending")];
    store._enqueue(1, "confirmed");

    await store.flushQueue({ onConflict, onClockInRequired });

    expect(store.offlineQueue).toHaveLength(0); // dropped, as before
    expect(onConflict).toHaveBeenCalledOnce();
    expect(onClockInRequired).not.toHaveBeenCalled();
  });

  it("advanceStatus does not enqueue a 409 not_clocked_in and stashes lastAdvanceError", async () => {
    api.patch.mockRejectedValueOnce(notClockedInErr());

    const store = useWaiterStore();
    store.orders = [makeOrder(1, "pending")];

    const ok = await store.advanceStatus(1);

    expect(ok).toBe(false);
    expect(store.orders[0].status).toBe("pending"); // optimistic update reverted
    expect(store.offlineQueue).toHaveLength(0); // NOT enqueued for retry
    expect(store.lastAdvanceError).toEqual({
      detail: "You are not clocked in. Clock in before handling orders.",
      code: "not_clocked_in",
    });
  });

  it("advanceStatus clears lastAdvanceError on success", async () => {
    api.patch.mockResolvedValueOnce({ data: {} });

    const store = useWaiterStore();
    store.orders = [makeOrder(1, "pending")];
    store.lastAdvanceError = { code: "not_clocked_in" };

    const ok = await store.advanceStatus(1);

    expect(ok).toBe(true);
    expect(store.lastAdvanceError).toBeNull();
  });

  // ── markPaid ───────────────────────────────────────────────────────────────

  it("markPaid sends idempotency_key when provided", async () => {
    api.post.mockResolvedValueOnce({ data: { payment_status: "paid", completed: false } });

    const store = useWaiterStore();
    store.orders = [makeOrder(1, "confirmed")];
    await store.markPaid(1, "my-settle-key");

    expect(api.post).toHaveBeenCalledWith(
      "/owner/orders/1/mark-paid/",
      expect.objectContaining({ idempotency_key: "my-settle-key" })
    );
  });

  it("markPaid omits idempotency_key when not provided", async () => {
    api.post.mockResolvedValueOnce({ data: { payment_status: "paid", completed: false } });

    const store = useWaiterStore();
    store.orders = [makeOrder(1, "confirmed")];
    await store.markPaid(1); // no key

    // idempotency_key should NOT be in body
    expect(api.post).toHaveBeenCalledWith(
      "/owner/orders/1/mark-paid/",
      expect.not.objectContaining({ idempotency_key: expect.anything() })
    );
  });

  // ── getters ────────────────────────────────────────────────────────────────

  it("pendingCount returns number of pending orders", async () => {
    api.get.mockResolvedValueOnce({
      data: {
        results: [makeOrder(1, "pending"), makeOrder(2, "pending"), makeOrder(3, "confirmed")],
        count: 3,
      },
    });
    const store = useWaiterStore();
    await store.fetchOrders();
    expect(store.pendingCount).toBe(2);
  });

  it("byStatus groups orders by status", async () => {
    api.get.mockResolvedValueOnce({
      data: {
        results: [makeOrder(1, "pending"), makeOrder(2, "ready"), makeOrder(3, "pending")],
        count: 3,
      },
    });
    const store = useWaiterStore();
    await store.fetchOrders();
    expect(store.byStatus.pending).toHaveLength(2);
    expect(store.byStatus.ready).toHaveLength(1);
    expect(store.byStatus.confirmed).toHaveLength(0);
  });

  it("nextStatus returns correct next status (fulfillment-aware)", () => {
    const store = useWaiterStore();
    expect(store.nextStatus({ status: "pending" })).toBe("confirmed");
    expect(store.nextStatus({ status: "confirmed" })).toBe("preparing");
    expect(store.nextStatus({ status: "preparing" })).toBe("ready");
    // Pickup: ready → completed (picked up)
    expect(store.nextStatus({ status: "ready", fulfillment_type: "pickup" })).toBe("completed");
    // Delivery: ready → out_for_delivery → completed
    expect(store.nextStatus({ status: "ready", fulfillment_type: "delivery" })).toBe("out_for_delivery");
    expect(store.nextStatus({ status: "out_for_delivery", fulfillment_type: "delivery" })).toBe("completed");
    // Dine-in unpaid: finished by Settle, not a plain advance
    expect(store.nextStatus({ status: "ready", fulfillment_type: "table" })).toBeNull();
    expect(store.nextStatus({ status: "completed" })).toBeNull();
  });

  it("queueLength reflects offlineQueue size", () => {
    const store = useWaiterStore();
    expect(store.queueLength).toBe(0);
    store._enqueue(1, "confirmed");
    expect(store.queueLength).toBe(1);
  });

  // ── setFlushCallbacks ──────────────────────────────────────────────────────

  it("setFlushCallbacks registers callbacks used during flush", async () => {
    const err = Object.assign(new Error("400"), { response: { status: 400 } });
    api.patch.mockRejectedValueOnce(err);

    const onPermError = vi.fn();
    const store = useWaiterStore();
    store.setFlushCallbacks({ onPermError });
    store.orders = [makeOrder(1, "pending")];
    store._enqueue(1, "confirmed");

    // Simulate coming online — should use registered callbacks
    store.isOnline = true;
    await store.flushQueue({ onPermError: store._flushCallbacks.onPermError });

    expect(onPermError).toHaveBeenCalledOnce();
  });

  // ── autoDirtyTableIfEmpty (Wave 4 — table-turn parity) ──────────────────────

  it("autoDirtyTableIfEmpty PATCHes the table dirty when no active orders remain", async () => {
    api.patch.mockResolvedValueOnce({ data: {} });
    const store = useWaiterStore();
    store.orders = []; // last order already removed by the settle path
    const order = makeOrder(1, "ready"); // fulfillment_type "table", table_label "Table 1"

    const dirtied = await store.autoDirtyTableIfEmpty(order, { tableId: 7, enabled: true });

    expect(dirtied).toBe(true);
    expect(api.patch).toHaveBeenCalledWith("/staff/tables/7/status/", { status: "dirty" });
  });

  it("autoDirtyTableIfEmpty does NOT fire when another active order remains on the table", async () => {
    const store = useWaiterStore();
    const settled = makeOrder(1, "ready");
    const stillOpen = { ...makeOrder(2, "preparing"), table_label: "Table 1" };
    store.orders = [stillOpen]; // same table_label still active

    const dirtied = await store.autoDirtyTableIfEmpty(settled, { tableId: 7, enabled: true });

    expect(dirtied).toBe(false);
    expect(api.patch).not.toHaveBeenCalled();
  });

  // DEFAULT-PRESERVING GUARD: with the table-state feature not in use (no
  // tableId) OR explicitly disabled, the settle flow is unchanged — no PATCH.
  it("autoDirtyTableIfEmpty is a no-op without a tableId (table-state feature not in use)", async () => {
    const store = useWaiterStore();
    store.orders = [];
    const dirtied = await store.autoDirtyTableIfEmpty(makeOrder(1, "ready"), { tableId: null, enabled: true });
    expect(dirtied).toBe(false);
    expect(api.patch).not.toHaveBeenCalled();
  });

  it("autoDirtyTableIfEmpty is a no-op when disabled (enabled: false preserves behavior)", async () => {
    const store = useWaiterStore();
    store.orders = [];
    const dirtied = await store.autoDirtyTableIfEmpty(makeOrder(1, "ready"), { tableId: 7, enabled: false });
    expect(dirtied).toBe(false);
    expect(api.patch).not.toHaveBeenCalled();
  });

  it("autoDirtyTableIfEmpty ignores non-table (pickup/delivery) orders", async () => {
    const store = useWaiterStore();
    store.orders = [];
    const pickup = { ...makeOrder(1, "ready"), fulfillment_type: "pickup", table_label: null };
    const dirtied = await store.autoDirtyTableIfEmpty(pickup, { tableId: 7, enabled: true });
    expect(dirtied).toBe(false);
    expect(api.patch).not.toHaveBeenCalled();
  });

  it("autoDirtyTableIfEmpty swallows a failed PATCH and returns false (never breaks settle)", async () => {
    api.patch.mockRejectedValueOnce(new Error("500"));
    const store = useWaiterStore();
    store.orders = [];
    const dirtied = await store.autoDirtyTableIfEmpty(makeOrder(1, "ready"), { tableId: 7, enabled: true });
    expect(dirtied).toBe(false);
  });

  // ── R7-20: still-busy keys on table_slug, not label ───────────────────

  it("R7-20: autoDirtyTableIfEmpty dirties when only the OTHER same-label table has an active order", async () => {
    api.patch.mockResolvedValueOnce({ data: {} });
    const store = useWaiterStore();
    // Same label "T1" on two slugs; the other table's order must not block this table's dirty.
    store.orders = [{ ...makeOrder(2, "preparing"), table_label: "T1", table_slug: "t1-b" }];
    const settled = { ...makeOrder(1, "ready"), table_label: "T1", table_slug: "t1-a" };

    const dirtied = await store.autoDirtyTableIfEmpty(settled, { tableId: 7, enabled: true });

    expect(dirtied).toBe(true);
    expect(api.patch).toHaveBeenCalledWith("/staff/tables/7/status/", { status: "dirty" });
  });

  it("R7-20: autoDirtyTableIfEmpty does NOT fire when another order remains on the SAME slug", async () => {
    const store = useWaiterStore();
    store.orders = [{ ...makeOrder(2, "preparing"), table_label: "T1", table_slug: "t1-a" }];
    const settled = { ...makeOrder(1, "ready"), table_label: "T1", table_slug: "t1-a" };

    const dirtied = await store.autoDirtyTableIfEmpty(settled, { tableId: 7, enabled: true });

    expect(dirtied).toBe(false);
    expect(api.patch).not.toHaveBeenCalled();
  });

  // ── R7-17: postPayment drops only a completed order ───────────────────

  it("R7-17: postPayment keeps a merely-paid order in the active list", async () => {
    api.post.mockResolvedValueOnce({
      data: { payment_status: "paid", amount_paid: "20.00", outstanding: "0.00", completed: false, status: "preparing" },
    });
    const store = useWaiterStore();
    store.orders = [{ ...makeOrder(1, "preparing"), table_label: "T1", table_slug: "t1-a" }];

    const { data } = await store.postPayment(1, "cash", null);

    expect(data.completed).toBe(false);
    expect(store.orders).toHaveLength(1);
    expect(store.orders[0].payment_status).toBe("paid");
  });

  it("R7-17: postPayment drops a completed (READY + paid) order from the active list", async () => {
    api.post.mockResolvedValueOnce({
      data: { payment_status: "paid", amount_paid: "20.00", outstanding: "0.00", completed: true, status: "ready" },
    });
    const store = useWaiterStore();
    store.orders = [{ ...makeOrder(1, "ready"), table_label: "T1", table_slug: "t1-a" }];

    const { data } = await store.postPayment(1, "cash", null);

    expect(data.completed).toBe(true);
    expect(store.orders).toHaveLength(0);
  });

  // ── R8-27: postPayment syncs table_slug from the payload ──────────────

  it("R8-27: postPayment syncs table_slug so slug-keyed auto-dirty survives a payload swap", async () => {
    api.post.mockResolvedValueOnce({
      data: { payment_status: "paid", amount_paid: "20.00", outstanding: "0.00", completed: false, status: "ready", table_slug: "t1-a" },
    });
    api.patch.mockResolvedValueOnce({ data: {} });
    const store = useWaiterStore();
    // The in-memory order lost its slug (e.g. swapped in from an older
    // payload shape); the other section's "T1" order stays active.
    store.orders = [
      { ...makeOrder(1, "ready"), table_label: "T1", table_slug: "" },
      { ...makeOrder(2, "preparing"), table_label: "T1", table_slug: "t1-b" },
    ];

    const { data } = await store.postPayment(1, "cash", null);

    expect(data.completed).toBe(false);
    expect(store.orders).toHaveLength(2);
    // The payload slug landed on the in-memory order.
    expect(store.orders[0].table_slug).toBe("t1-a");
    // And slug-keyed auto-dirty now sees only the OTHER table's order as
    // still busy, so this table dirties.
    const settled = store.orders[0];
    store.orders = [store.orders[1]];
    const dirtied = await store.autoDirtyTableIfEmpty(settled, { tableId: 7, enabled: true });
    expect(dirtied).toBe(true);
    expect(api.patch).toHaveBeenCalledWith("/staff/tables/7/status/", { status: "dirty" });
  });
});

describe("useWaiterStore re-entry guards (QR/POS/driver round)", () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    vi.clearAllMocks();
    localStorageMock.clear();
  });

  it("advanceStatus second call while in flight does not PATCH a status skip", async () => {
    let resolvePatch;
    api.patch.mockImplementationOnce(() => new Promise((r) => { resolvePatch = r; }));
    const store = useWaiterStore();
    store.orders = [makeOrder(1, "pending")];
    const first = store.advanceStatus(1);
    expect(store.orders[0].status).toBe("confirmed");
    const second = await store.advanceStatus(1);
    expect(second).toBeTruthy(); // no-op, not a failure toast
    expect(api.patch).toHaveBeenCalledTimes(1);
    expect(store.orders[0].status).toBe("confirmed"); // not skipped to preparing
    resolvePatch({ data: {} });
    await first;
  });

  it("toggleItemReady second call while in flight is a no-op", async () => {
    let resolvePatch;
    api.patch.mockImplementationOnce(() => new Promise((r) => { resolvePatch = r; }));
    const store = useWaiterStore();
    store.orders = [{ ...makeOrder(1, "preparing"), items: [{ id: 9, is_ready: false }] }];
    const first = store.toggleItemReady(1, 9, true);
    expect(await store.toggleItemReady(1, 9, false)).toBe(true);
    expect(api.patch).toHaveBeenCalledTimes(1);
    expect(store.orders[0].items[0].is_ready).toBe(true);
    resolvePatch({ data: {} });
    expect(await first).toBe(true);
  });
});
