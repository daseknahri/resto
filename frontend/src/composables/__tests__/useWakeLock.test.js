/**
 * Unit tests for useWakeLock options (Wave D-A P0 #5): held while enabled
 * (driver online-idle), released when disabled (offline), low-battery
 * release for non-essential locks, no-arg behaviour unchanged.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { defineComponent, h, ref } from "vue";
import { mount, flushPromises } from "@vue/test-utils";
import { useWakeLock } from "../useWakeLock";

const makeSentinel = () => ({
  release: vi.fn(() => Promise.resolve()),
  addEventListener: vi.fn(),
});

let sentinel;
let battery;

const mountWith = (setupFn) =>
  mount(
    defineComponent({
      setup() {
        setupFn();
        return () => h("div");
      },
    }),
  );

describe("useWakeLock", () => {
  beforeEach(() => {
    sentinel = makeSentinel();
    battery = {
      level: 0.8,
      charging: false,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    };
    Object.defineProperty(navigator, "wakeLock", {
      value: { request: vi.fn(() => Promise.resolve(sentinel)) },
      configurable: true,
    });
    Object.defineProperty(navigator, "getBattery", {
      value: vi.fn(() => Promise.resolve(battery)),
      configurable: true,
    });
    Object.defineProperty(document, "visibilityState", {
      value: "visible",
      configurable: true,
    });
  });

  afterEach(() => {
    delete navigator.wakeLock;
    delete navigator.getBattery;
  });

  it("acquires on mount with no options (existing callers unchanged)", async () => {
    const w = mountWith(() => useWakeLock());
    await flushPromises();
    expect(navigator.wakeLock.request).toHaveBeenCalledWith("screen");
    w.unmount();
    expect(sentinel.release).toHaveBeenCalled();
  });

  it("holds while enabled (online-idle) and releases when disabled (offline)", async () => {
    const online = ref(false);
    const w = mountWith(() => useWakeLock({ enabled: online }));
    await flushPromises();
    expect(navigator.wakeLock.request).not.toHaveBeenCalled();

    online.value = true; // go online, no active job: still held
    await flushPromises();
    expect(navigator.wakeLock.request).toHaveBeenCalledTimes(1);

    online.value = false; // go offline: battery-aware release
    await flushPromises();
    expect(sentinel.release).toHaveBeenCalled();
    w.unmount();
  });

  it("does not acquire on low battery unless essential", async () => {
    battery.level = 0.1;
    battery.charging = false;
    const essential = ref(false);
    const w = mountWith(() =>
      useWakeLock({ enabled: ref(true), essential: () => essential.value }),
    );
    await flushPromises();
    expect(navigator.wakeLock.request).not.toHaveBeenCalled();

    essential.value = true; // active job starts: hold despite low battery
    await flushPromises();
    expect(navigator.wakeLock.request).toHaveBeenCalledTimes(1);
    w.unmount();
  });
});
