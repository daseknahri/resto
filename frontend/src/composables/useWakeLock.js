import { onActivated, onDeactivated, onMounted, onUnmounted, ref, unref, watch } from "vue";

/**
 * Screen Wake Lock composable.
 *
 * - Feature-detects navigator.wakeLock before any call.
 * - Requests a 'screen' lock when the page is visible.
 * - Re-acquires on visibilitychange — the browser auto-releases the lock
 *   when the tab is hidden, so we must re-request on each show.
 * - KeepAlive-correct: releases on onDeactivated (navigating away should not
 *   keep another page's screen awake), re-acquires on onActivated. For a
 *   non-KeepAlive host these two hooks simply never fire.
 * - Releases and cleans up on component unmount.
 *
 * Options (Wave D-A, driver screen-off idle):
 *   enabled   ref/getter/boolean, default true. The lock is held only while
 *             truthy and released the moment it goes falsy — the driver page
 *             passes its online state, so an online-idle driver waiting for
 *             offers keeps the screen awake (previously only an active job
 *             did, and idle drivers slept out of dispatch), while going
 *             offline releases immediately (battery-aware).
 *   essential ref/getter/boolean, default false. When the battery is low
 *             (<15%) and discharging, a non-essential lock is released/not
 *             acquired; an essential one (active job) is kept regardless.
 *
 * Usage:
 *   useWakeLock();   // call inside setup(), no return value needed
 *   useWakeLock({ enabled: online, essential: hasActiveJob });
 */
const LOW_BATTERY_LEVEL = 0.15;

const _resolve = (value, fallback) => {
  if (value === undefined) return fallback;
  return Boolean(typeof value === "function" ? value() : unref(value));
};

export function useWakeLock(options = {}) {
  const supported = typeof navigator !== "undefined" && "wakeLock" in navigator;
  const active = ref(false);
  let sentinel = null;
  let acquiring = false; // in-flight guard: onMounted + onActivated both fire on first mount
  let battery = null;
  let deactivated = false;

  const batterySaverBlocks = () =>
    battery !== null &&
    !battery.charging &&
    typeof battery.level === "number" &&
    battery.level < LOW_BATTERY_LEVEL &&
    !_resolve(options.essential, false);

  const shouldHold = () => _resolve(options.enabled, true) && !deactivated && !batterySaverBlocks();

  const acquire = async () => {
    if (!supported || !shouldHold()) return;
    if (typeof document !== "undefined" && document.visibilityState !== "visible") return;
    if (sentinel || acquiring) return; // already held or a request is in flight
    acquiring = true;
    try {
      sentinel = await navigator.wakeLock.request("screen");
      active.value = true;
      sentinel.addEventListener("release", () => {
        sentinel = null;
        active.value = false;
      });
      // Enabled may have flipped while the request was in flight.
      if (!shouldHold()) await release();
    } catch {
      // SecurityError (feature policy) or NotAllowedError — silently ignore
      sentinel = null;
      active.value = false;
    } finally {
      acquiring = false;
    }
  };

  const release = async () => {
    if (sentinel) {
      try {
        await sentinel.release();
      } catch {
        /* ignore */
      }
      sentinel = null;
      active.value = false;
    }
  };

  const sync = () => {
    if (shouldHold()) acquire();
    else release();
  };

  const onVisibilityChange = () => {
    if (typeof document !== "undefined" && document.visibilityState === "visible") {
      // Re-acquire after tab becomes visible — the browser released it while hidden
      sync();
    }
  };

  const onBatteryChange = () => sync();

  // Track reactive enabled/essential sources (refs, computeds, or getters
  // reading refs). A plain boolean needs no watcher.
  if (options.enabled !== undefined || options.essential !== undefined) {
    watch(
      () => [_resolve(options.enabled, true), _resolve(options.essential, false)],
      sync,
    );
  }

  onMounted(() => {
    if (typeof document !== "undefined") {
      document.addEventListener("visibilitychange", onVisibilityChange);
    }
    if (typeof navigator !== "undefined" && typeof navigator.getBattery === "function") {
      // Wait for the battery state before the first acquire, so a low-battery
      // non-essential lock is never grabbed just to be released a tick later.
      // A hung getBattery must not block the lock forever: sync anyway after 1s.
      let batterySettled = false;
      const settle = () => {
        if (!batterySettled) {
          batterySettled = true;
          sync();
        }
      };
      setTimeout(settle, 1000);
      navigator
        .getBattery()
        .then((b) => {
          battery = b;
          battery.addEventListener?.("levelchange", onBatteryChange);
          battery.addEventListener?.("chargingchange", onBatteryChange);
          settle();
        })
        .catch(settle);
    } else {
      sync();
    }
  });

  // KeepAlive: give the lock back while this page is parked behind another.
  onActivated(() => {
    deactivated = false;
    sync();
  });
  onDeactivated(() => {
    deactivated = true;
    release();
  });

  onUnmounted(() => {
    release();
    if (typeof document !== "undefined") {
      document.removeEventListener("visibilitychange", onVisibilityChange);
    }
    battery?.removeEventListener?.("levelchange", onBatteryChange);
    battery?.removeEventListener?.("chargingchange", onBatteryChange);
  });

  return { supported, active, acquire, release, sync };
}
