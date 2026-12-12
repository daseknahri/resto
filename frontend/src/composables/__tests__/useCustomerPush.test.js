/**
 * Wave D-A — push subscribe failure is surfaced, not swallowed.
 *
 * The composable holds module-level state, so each test re-imports it fresh
 * (vi.resetModules) with the browser push surface stubbed per scenario.
 */
import { describe, it, expect, beforeEach, vi } from "vitest";

vi.mock("../../lib/api", () => ({
  default: { get: vi.fn(), post: vi.fn(), delete: vi.fn() },
}));

let api;

function stubBrowser({ permission = "granted", subscribeImpl = null } = {}) {
  const sub = {
    endpoint: "https://push.example/sub",
    toJSON: () => ({
      endpoint: "https://push.example/sub",
      keys: { p256dh: "k", auth: "a" },
    }),
    unsubscribe: vi.fn(async () => true),
  };
  const reg = {
    pushManager: {
      getSubscription: vi.fn(async () => null),
      subscribe: subscribeImpl || vi.fn(async () => sub),
    },
  };
  vi.stubGlobal("Notification", {
    permission,
    requestPermission: vi.fn(async () => permission),
  });
  vi.stubGlobal("PushManager", function PushManager() {});
  Object.defineProperty(window, "PushManager", {
    value: function PushManager() {},
    configurable: true,
  });
  Object.defineProperty(navigator, "serviceWorker", {
    value: {
      register: vi.fn(async () => reg),
      ready: Promise.resolve(reg),
      getRegistration: vi.fn(async () => reg),
    },
    configurable: true,
  });
  return { reg, sub };
}

async function freshPush() {
  vi.resetModules();
  api = (await import("../../lib/api")).default;
  api.get.mockReset();
  api.post.mockReset();
  const mod = await import("../useCustomerPush");
  return mod.useCustomerPush();
}

describe("useCustomerPush status surfacing", () => {
  beforeEach(() => {
    localStorage.clear();
  });

  it("reports disabled when the server has no VAPID keys", async () => {
    stubBrowser();
    const push = await freshPush();
    api.get.mockResolvedValue({ data: { enabled: false, public_key: null } });
    const res = await push.subscribe();
    expect(res).toEqual({ ok: false, reason: "disabled" });
    expect(push.status.value).toBe("disabled");
    expect(push.lastError.value).toBe("disabled");
    expect(push.subscribed.value).toBe(false);
  });

  it("reports denied when notification permission is refused", async () => {
    stubBrowser({ permission: "denied" });
    const push = await freshPush();
    api.get.mockResolvedValue({ data: { enabled: true, public_key: "AQID" } });
    const res = await push.subscribe();
    expect(res).toEqual({ ok: false, reason: "denied" });
    expect(push.status.value).toBe("denied");
  });

  it("reports error when the push subscribe itself throws", async () => {
    stubBrowser({
      subscribeImpl: vi.fn(async () => {
        throw new Error("push service down");
      }),
    });
    const push = await freshPush();
    api.get.mockResolvedValue({ data: { enabled: true, public_key: "AQID" } });
    const res = await push.subscribe();
    expect(res).toEqual({ ok: false, reason: "error" });
    expect(push.status.value).toBe("error");
  });

  it("reports subscribed on success and clears lastError", async () => {
    stubBrowser();
    const push = await freshPush();
    api.get.mockResolvedValue({ data: { enabled: true, public_key: "AQID" } });
    api.post.mockResolvedValue({ data: {} });
    const res = await push.subscribe();
    expect(res).toEqual({ ok: true, reason: null });
    expect(push.status.value).toBe("subscribed");
    expect(push.lastError.value).toBe(null);
    expect(api.post).toHaveBeenCalledWith(
      "/customer/push-subscribe/",
      expect.objectContaining({ endpoint: "https://push.example/sub" }),
    );
  });

  it("reports unsupported instead of silently returning (FE banner case)", async () => {
    // Undo earlier tests' browser stubs: jsdom surface is unsupported.
    vi.unstubAllGlobals();
    delete window.PushManager;
    const push = await freshPush();
    const res = await push.subscribe();
    expect(res).toEqual({ ok: false, reason: "unsupported" });
    expect(push.lastError.value).toBe("unsupported");
    expect(push.subscribed.value).toBe(false);
    await expect(push.autoRestore()).resolves.toEqual({
      ok: false,
      reason: "unsupported",
    });
  });
});
