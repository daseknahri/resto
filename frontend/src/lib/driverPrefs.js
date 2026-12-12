// Wave D-C driver preferences: navigation app choice, low-bandwidth mode,
// driver language. All persisted in localStorage, all reversible defaults:
// Google Maps, low-bandwidth OFF, French driver default (Darija one tap).
const NAV_KEY = "kepoli.driver.navApp";
const LOW_BW_KEY = "kepoli.driver.lowBandwidth";
const LANG_KEY = "kepoli.driver.lang";

const read = (key) => {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
};
const write = (key, value) => {
  try {
    localStorage.setItem(key, value);
  } catch {
    /* storage unavailable — runtime-only preference */
  }
};

export const NAV_APPS = ["google", "waze"];

export const getNavApp = () => (read(NAV_KEY) === "waze" ? "waze" : "google");
export const setNavApp = (app) => write(NAV_KEY, app === "waze" ? "waze" : "google");

/** Deep link for the remembered navigation app. Coords win over address. */
export const navigationUrl = (app, lat, lng, address) => {
  const hasCoords = lat != null && lng != null && lat !== "" && lng !== "";
  if (app === "waze") {
    return hasCoords
      ? `https://waze.com/ul?ll=${lat},${lng}&navigate=yes`
      : `https://waze.com/ul?q=${encodeURIComponent(address || "")}&navigate=yes`;
  }
  return hasCoords
    ? `https://www.google.com/maps/dir/?api=1&destination=${lat},${lng}`
    : `https://www.google.com/maps/dir/?api=1&destination=${encodeURIComponent(address || "")}`;
};

export const getLowBandwidth = () => read(LOW_BW_KEY) === "1";
export const setLowBandwidth = (on) => write(LOW_BW_KEY, on ? "1" : "0");

/**
 * Low-bandwidth polling: stretch the normal cadence (WS/push still carry
 * offers instantly; ETag 304s already make idle polls cheap). Active work
 * keeps a usable beat; idle relaxes hard.
 */
export const lowBandwidthPollMs = (baseMs, { active = false } = {}) => {
  if (!baseMs) return baseMs;
  return active ? Math.max(baseMs * 3, 15000) : Math.max(baseMs * 4, 60000);
};

export const getDriverLang = () => read(LANG_KEY) || "";
export const setDriverLang = (code) => write(LANG_KEY, String(code || ""));
