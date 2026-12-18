import { describe, expect, it, vi, afterEach } from "vitest";
import { resetTurnstile, turnstileSiteKey } from "../turnstile";

describe("turnstile seam", () => {
  afterEach(() => {
    vi.unstubAllEnvs();
    delete window.turnstile;
  });

  it("is disabled when no site key is configured", () => {
    vi.stubEnv("VITE_TURNSTILE_SITE_KEY", "");
    expect(turnstileSiteKey()).toBe("");
  });

  it("returns the trimmed site key when configured", () => {
    vi.stubEnv("VITE_TURNSTILE_SITE_KEY", " 0x4AAAAAAA ");
    expect(turnstileSiteKey()).toBe("0x4AAAAAAA");
  });

  it("reset is a no-op without the widget script", () => {
    expect(() => resetTurnstile(null)).not.toThrow();
    expect(() => resetTurnstile("w1")).not.toThrow();
  });

  it("reset delegates to window.turnstile when present", () => {
    window.turnstile = { reset: vi.fn() };
    resetTurnstile("w1");
    expect(window.turnstile.reset).toHaveBeenCalledWith("w1");
  });
});
