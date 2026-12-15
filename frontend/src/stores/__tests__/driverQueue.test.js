/**
 * Unit tests for useDriverQueueStore (Wave D-A P0 #4): persisted offline
 * queue for accept/decline/status/delivered, idempotent replay,
 * already-applied = success, permanent failures kept visible, proof-photo
 * persistence with a size guard.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { setActivePinia, createPinia } from "pinia";

vi.mock("../../lib/api", () => ({
  default: { get: vi.fn(), post: vi.fn(), patch: vi.fn() },
}));
import api from "../../lib/api";

let _keySeq = 0;
vi.mock("../../lib/idempotency", () => ({
  newIdempotencyKey: vi.fn(() => `test-key-${++_keySeq}`),
}));

import {
  useDriverQueueStore,
  DRIVER_QUEUE_STORAGE_KEY,
  DRIVER_PHOTO_MAX_BYTES,
} from "../driverQueue";

const setOnline = (value) => {
  Object.defineProperty(navigator, "onLine", { value, configurable: true });
};

const networkError = () => Object.assign(new Error("Network Error"), { response: undefined });
const httpError = (status, data = {}) =>
  Object.assign(new Error(`HTTP ${status}`), { response: { status, data } });

describe("useDriverQueueStore", () => {
  beforeEach(() => {
    localStorage.clear();
    vi.clearAllMocks();
    _keySeq = 0;
    setOnline(true);
    setActivePinia(createPinia());
  });

  afterEach(() => {
    setOnline(true);
    vi.useRealTimers();
  });

  it("persists queued entries across an app kill (store re-creation)", () => {
    const store = useDriverQueueStore();
    store.enqueue({
      kind: "delivered",
      jobId: 7,
      payload: { status: "delivered", code: "123456", cash_collected: "85.00" },
    });
    expect(JSON.parse(localStorage.getItem(DRIVER_QUEUE_STORAGE_KEY))).toHaveLength(1);

    // Simulate app kill + relaunch: fresh pinia, queue reloads from storage.
    setActivePinia(createPinia());
    const revived = useDriverQueueStore();
    expect(revived.entries).toHaveLength(1);
    expect(revived.entries[0].payload.code).toBe("123456");
    expect(revived.entries[0].payload.cash_collected).toBe("85.00");
    expect(revived.entries[0].state).toBe("queued");
  });

  it("reloads a mid-flush entry as queued, not stuck syncing", () => {
    localStorage.setItem(
      DRIVER_QUEUE_STORAGE_KEY,
      JSON.stringify([
        {
          id: "k1",
          kind: "status",
          jobId: 3,
          payload: { status: "picked_up" },
          photo: null,
          queuedAt: Date.now(),
          attempts: 1,
          state: "syncing",
        },
      ]),
    );
    const store = useDriverQueueStore();
    expect(store.entries[0].state).toBe("queued");
  });

  it("dedupes the same logical action, keeping the idempotency key and newest cash/code", () => {
    const store = useDriverQueueStore();
    const first = store.enqueue({
      kind: "delivered",
      jobId: 7,
      payload: { status: "delivered", code: "111111", cash_collected: "50" },
    });
    const second = store.enqueue({
      kind: "delivered",
      jobId: 7,
      payload: { status: "delivered", code: "222222", cash_collected: "85" },
    });
    expect(store.entries).toHaveLength(1);
    expect(second.id).toBe(first.id);
    expect(second.payload.code).toBe("222222");
    expect(second.payload.cash_collected).toBe("85");
  });

  it("submit queues immediately when offline without calling the API", async () => {
    setOnline(false);
    const store = useDriverQueueStore();
    store.isOnline = false;
    const result = await store.submit({ kind: "accept", jobId: 9 });
    expect(result.queued).toBe(true);
    expect(api.post).not.toHaveBeenCalled();
    expect(store.entries[0].kind).toBe("accept");
  });

  it("submit queues on a transient failure and flush replays it with the same key", async () => {
    // Fake timers: submit schedules a 2s backoff flush that must not fire
    // mid-suite under load and consume later tests' mock responses.
    vi.useFakeTimers();
    const store = useDriverQueueStore();
    api.patch.mockRejectedValueOnce(networkError());
    const result = await store.submit({
      kind: "status",
      jobId: 4,
      payload: { status: "picked_up" },
    });
    expect(result.queued).toBe(true);
    expect(store.isOnline).toBe(true);
    expect(api.patch).toHaveBeenCalledTimes(1);
    expect(store.entries).toHaveLength(1);
    expect(result.entry.state).toBe("queued");
    const key = result.entry.id;

    const onSynced = vi.fn();
    store.setCallbacks({ onSynced });
    api.patch.mockResolvedValueOnce({ data: { id: 4, status: "picked_up" } });
    expect(store.queuedEntries).toHaveLength(1);
    expect(store.isSyncing).toBe(false);
    const flushed = await store.flushQueue();
    expect(api.patch).toHaveBeenCalledTimes(2);
    expect(flushed.synced).toBe(1);
    expect(store.entries).toHaveLength(0);
    expect(api.patch).toHaveBeenLastCalledWith("/driver/jobs/4/status/", {
      status: "picked_up",
      idempotency_key: key,
    });
    expect(onSynced).toHaveBeenCalledTimes(1);
    expect(JSON.parse(localStorage.getItem(DRIVER_QUEUE_STORAGE_KEY))).toHaveLength(0);
  });

  it("submit throws permanent errors (wrong code) instead of queueing them", async () => {
    const store = useDriverQueueStore();
    api.patch.mockRejectedValueOnce(httpError(400, { code: "bad_delivery_code" }));
    await expect(
      store.submit({
        kind: "delivered",
        jobId: 7,
        payload: { status: "delivered", code: "000000" },
      }),
    ).rejects.toMatchObject({ response: { status: 400 } });
    expect(store.entries).toHaveLength(0);
  });

  it("flush treats already-applied as success (replay-safe)", async () => {
    const store = useDriverQueueStore();
    store.enqueue({
      kind: "delivered",
      jobId: 7,
      payload: { status: "delivered", code: "123456", cash_collected: "85" },
    });
    api.patch.mockRejectedValueOnce(httpError(409, { code: "already_delivered" }));
    const flushed = await store.flushQueue();
    expect(flushed.synced).toBe(1);
    expect(store.entries).toHaveLength(0);
  });

  it("flush treats a 409 showing the job already in the target state as success", async () => {
    const store = useDriverQueueStore();
    store.enqueue({ kind: "status", jobId: 4, payload: { status: "picked_up" } });
    api.patch.mockRejectedValueOnce(httpError(409, { current_status: "picked_up" }));
    const flushed = await store.flushQueue();
    expect(flushed.synced).toBe(1);
    expect(store.entries).toHaveLength(0);
  });

  it("keeps permanently-failed entries visible and retries them on demand", async () => {
    const store = useDriverQueueStore();
    const onFailed = vi.fn();
    store.setCallbacks({ onFailed });
    store.enqueue({
      kind: "delivered",
      jobId: 7,
      payload: { status: "delivered", code: "123456", cash_collected: "85" },
    });
    api.patch.mockRejectedValueOnce(httpError(409, { code: "conflict" }));
    const flushed = await store.flushQueue();
    expect(flushed.failed).toBe(1);
    // Not dropped: the code/cash are still there for the driver to see.
    expect(store.failedEntries).toHaveLength(1);
    expect(store.failedEntries[0].payload.cash_collected).toBe("85");
    expect(onFailed).toHaveBeenCalledTimes(1);

    api.patch.mockResolvedValueOnce({ data: { id: 7, status: "delivered" } });
    await store.retryFailed();
    expect(store.entries).toHaveLength(0);
  });

  it("flush stops at a transient failure to preserve order", async () => {
    vi.useFakeTimers();
    const store = useDriverQueueStore();
    store.enqueue({ kind: "status", jobId: 4, payload: { status: "at_restaurant" } });
    store.enqueue({ kind: "status", jobId: 5, payload: { status: "at_restaurant" } });
    api.patch.mockRejectedValueOnce(networkError());
    await store.flushQueue();
    expect(api.patch).toHaveBeenCalledTimes(1);
    expect(store.queuedEntries).toHaveLength(2);
  });

  it("persists a proof photo offline and replays it as multipart with cash", async () => {
    setOnline(false);
    const store = useDriverQueueStore();
    store.isOnline = false;
    const photo = new File(["fake-jpeg-bytes"], "proof.jpg", { type: "image/jpeg" });
    const result = await store.submit(
      { kind: "delivered", jobId: 7, payload: { status: "delivered", cash_collected: "85" } },
      { photoFile: photo },
    );
    expect(result.queued).toBe(true);
    expect(result.entry.photo.dataUrl).toContain("data:image/jpeg;base64,");

    // App kill: the photo survives in localStorage.
    setActivePinia(createPinia());
    const revived = useDriverQueueStore();
    expect(revived.entries[0].photo.dataUrl).toContain("base64,");

    api.patch.mockResolvedValueOnce({ data: { id: 7, status: "delivered" } });
    await revived.flushQueue();
    const [url, body, config] = api.patch.mock.calls[0];
    expect(url).toBe("/driver/jobs/7/status/");
    expect(body).toBeInstanceOf(FormData);
    expect(body.get("status")).toBe("delivered");
    expect(body.get("cash_collected")).toBe("85");
    expect(body.get("idempotency_key")).toBe(result.entry.id);
    expect(body.get("proof_photo")).toBeTruthy();
    expect(config.headers["Content-Type"]).toBe("multipart/form-data");
    expect(revived.entries).toHaveLength(0);
  });

  it("rejects an oversized photo that cannot be downscaled instead of losing it silently", async () => {
    setOnline(false);
    const store = useDriverQueueStore();
    store.isOnline = false;
    const big = new File(["x".repeat(DRIVER_PHOTO_MAX_BYTES + 10)], "big.jpg", {
      type: "image/jpeg",
    });
    await expect(
      store.submit(
        { kind: "delivered", jobId: 7, payload: { status: "delivered" } },
        { photoFile: big },
      ),
    ).rejects.toMatchObject({ code: "photo_too_large" });
    expect(store.entries).toHaveLength(0);
  });

  it("Wave D-B wire shapes: release/contact POST, arrived/return status PATCH", async () => {
    const store = useDriverQueueStore();
    api.post.mockResolvedValue({ data: { ok: true } });
    api.patch.mockResolvedValue({ data: { id: 7 } });
    await store.submit({ kind: "release", jobId: 7, payload: { reason: "too far" } });
    expect(api.post).toHaveBeenCalledWith("/driver/jobs/7/release/",
      expect.objectContaining({ reason: "too far", idempotency_key: expect.any(String) }));
    await store.submit({ kind: "contact", jobId: 7,
      payload: { channel: "whatsapp", target: "customer" } });
    expect(api.post).toHaveBeenCalledWith("/driver/jobs/7/contact-attempt/",
      expect.objectContaining({ channel: "whatsapp", target: "customer" }));
    await store.submit({ kind: "arrived", jobId: 7, payload: {} });
    expect(api.patch).toHaveBeenCalledWith("/driver/jobs/7/status/",
      expect.objectContaining({ status: "arrived_at_customer" }));
    await store.submit({ kind: "return", jobId: 7, payload: { reason: "refused" } });
    expect(api.patch).toHaveBeenCalledWith("/driver/jobs/7/status/",
      expect.objectContaining({ status: "returning", return_reason: "refused" }));
    // Amount-due close: explicit cash + confirm-full flag, no cash_state.
    await store.submit({ kind: "delivered", jobId: 7, payload: {
      status: "delivered", code: "123456", cash_collected: "85.00",
      confirm_cash_collected_full: true } });
    const deliveredCall = api.patch.mock.calls.at(-1);
    expect(deliveredCall[1]).toMatchObject({
      cash_collected: "85.00", confirm_cash_collected_full: true });
    expect(deliveredCall[1]).not.toHaveProperty("cash_state");
    expect(deliveredCall[1]).not.toHaveProperty("tendered_amount");
  });

  it("accept replay posts the idempotency key", async () => {
    const store = useDriverQueueStore();
    const entry = store.enqueue({ kind: "accept", jobId: 9 });
    api.post.mockResolvedValueOnce({ data: { id: 9, status: "assigned" } });
    await store.flushQueue();
    expect(api.post).toHaveBeenCalledWith("/driver/jobs/9/accept/", {
      idempotency_key: entry.id,
    });
    expect(store.entries).toHaveLength(0);
  });
  it("P1-8: foreign-driver entries never flush under another driver", async () => {
    const store = useDriverQueueStore();
    store.setDriverId(11);
    store.enqueue({ kind: "accept", jobId: 7, payload: {} });
    expect(store.entries[0].driverId).toBe("11");
    store.setDriverId(22);
    expect(store.foreignEntries).toHaveLength(1);
    api.post.mockResolvedValue({ data: {} });
    const result = await store.flushQueue();
    expect(api.post).not.toHaveBeenCalled();
    expect(result.foreign).toBe(1);
    expect(store.entries).toHaveLength(1);
    store.setDriverId(11);
    await store.flushQueue();
    expect(api.post).toHaveBeenCalledTimes(1);
    expect(store.entries).toHaveLength(0);
  });
  it("gap C: stamped entries never flush before identity is known", async () => {
    const store = useDriverQueueStore();
    store.setDriverId(11);
    store.enqueue({ kind: "accept", jobId: 8, payload: {} });
    store.setDriverId(null);
    api.post.mockResolvedValue({ data: {} });
    await store.flushQueue();
    expect(api.post).not.toHaveBeenCalled();
    expect(store.entries).toHaveLength(1);
  });

});
