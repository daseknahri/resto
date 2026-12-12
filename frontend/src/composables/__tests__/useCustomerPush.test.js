/**
 * useCustomerPush failure surfacing (Wave D-A P0 #5): subscribe() must
 * report failure (return value + lastError) instead of silently swallowing
 * it, so the driver page can show a re-subscribe banner. jsdom has no
 * PushManager/serviceWorker, which exercises the unsupported path.
 */
import { describe, it, expect, vi } from "vitest";

vi.mock("../../lib/api", () => ({
  default: { get: vi.fn(), post: vi.fn(), delete: vi.fn() },
}));

import { useCustomerPush } from "../useCustomerPush";

describe("useCustomerPush failure surfacing", () => {
  it("reports unsupported instead of silently returning", async () => {
    const push = useCustomerPush();
    expect(push.supported).toBe(false);
    await expect(push.subscribe()).resolves.toBe(false);
    expect(push.lastError.value).toBe("unsupported");
    expect(push.subscribed.value).toBe(false);
  });

  it("autoRestore reports false when it cannot restore", async () => {
    const push = useCustomerPush();
    await expect(push.autoRestore()).resolves.toBe(false);
  });
});
