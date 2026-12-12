/**
 * Wave D-A — driver realtime hook + generic channel backoff/auth-stop.
 *
 * Verifies:
 *   - useDriverRealtime targets ws(s)://<host>/ws/driver/ and forwards frames
 *   - reconnect backoff actually grows (2s -> 4s -> ...) instead of resetting
 *     on every retry (the pre-existing useRealtimeChannel bug)
 *   - a 4403 close (server rejected identity) stops reconnecting and reports
 *     'polling' so the page falls back instead of hammering the socket
 *   - disconnect() stops reconnects
 */
import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";

import { useDriverRealtime } from "../useDriverRealtime";
import { useRealtimeChannel } from "../useRealtimeChannel";

class FakeWebSocket {
  static instances = [];
  constructor(url) {
    this.url = url;
    this.closed = false;
    FakeWebSocket.instances.push(this);
  }
  close() {
    this.closed = true;
    this.onclose?.({ code: 1000 });
  }
  open() {
    this.onopen?.();
  }
  message(data) {
    this.onmessage?.({ data: JSON.stringify(data) });
  }
  serverClose(code) {
    this.onclose?.({ code });
  }
}

describe("useDriverRealtime", () => {
  beforeEach(() => {
    FakeWebSocket.instances = [];
    vi.stubGlobal("WebSocket", FakeWebSocket);
    vi.useFakeTimers();
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it("connects to /ws/driver/ and forwards offer frames", () => {
    const events = [];
    const rt = useDriverRealtime((event, payload) => events.push([event, payload]));
    rt.connect();
    const ws = FakeWebSocket.instances[0];
    expect(ws.url).toMatch(/\/ws\/driver\/$/);
    expect(rt.connectionState.value).toBe("connecting");
    ws.open();
    expect(rt.connected.value).toBe(true);
    ws.message({ event: "offer_new", payload: { job_id: 42, payout: "25.00" } });
    expect(events).toEqual([["offer_new", { job_id: 42, payout: "25.00" }]]);
    rt.disconnect();
    expect(rt.connectionState.value).toBe("idle");
  });

  it("reconnect backoff grows instead of resetting every retry", () => {
    const rt = useRealtimeChannel(() => "ws://host/ws/driver/", () => {});
    rt.connect();
    FakeWebSocket.instances[0].open();
    FakeWebSocket.instances[0].serverClose(1006);
    // First retry ~2s (+jitter): not yet at 1.9s, yes by 2.6s.
    vi.advanceTimersByTime(1900);
    expect(FakeWebSocket.instances).toHaveLength(1);
    vi.advanceTimersByTime(700);
    expect(FakeWebSocket.instances).toHaveLength(2);
    // Second failure: retry ~4s, so still nothing 2.6s later.
    FakeWebSocket.instances[1].serverClose(1006);
    vi.advanceTimersByTime(2600);
    expect(FakeWebSocket.instances).toHaveLength(2);
    vi.advanceTimersByTime(2000);
    expect(FakeWebSocket.instances).toHaveLength(3);
    rt.disconnect();
  });

  it("4403 auth rejection stops reconnecting and reports polling", () => {
    const rt = useDriverRealtime(() => {});
    rt.connect();
    FakeWebSocket.instances[0].serverClose(4403);
    expect(rt.connectionState.value).toBe("polling");
    expect(rt.connected.value).toBe(false);
    vi.advanceTimersByTime(120000);
    expect(FakeWebSocket.instances).toHaveLength(1);
  });

  it("disconnect during backoff cancels the pending reconnect", () => {
    const rt = useDriverRealtime(() => {});
    rt.connect();
    FakeWebSocket.instances[0].serverClose(1006);
    rt.disconnect();
    vi.advanceTimersByTime(120000);
    expect(FakeWebSocket.instances).toHaveLength(1);
    expect(rt.connectionState.value).toBe("idle");
  });
});
