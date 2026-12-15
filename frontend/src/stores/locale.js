import { defineStore } from "pinia";
import { DEFAULT_LOCALE, detectBrowserLocale, getLocaleDirection, normalizeLocale } from "../i18n/config";
import { ensureLocale } from "../i18n/localeLoader";

const storageKey = () => {
  if (typeof window === "undefined") return "resto.locale";
  return `resto.locale:${window.location.hostname || "default"}`;
};

const readStoredLocale = () => {
  if (typeof window === "undefined") return "";
  try {
    return String(window.localStorage.getItem(storageKey()) || "").trim();
  } catch {
    return "";
  }
};

const writeStoredLocale = (value) => {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.setItem(storageKey(), value);
  } catch {
    // Ignore storage write failures and keep runtime locale only.
  }
};

const applyDocumentLocale = (locale) => {
  if (typeof document === "undefined") return;
  const resolved = normalizeLocale(locale);
  const direction = getLocaleDirection(resolved);
  document.documentElement.lang = resolved;
  document.documentElement.dir = direction;
  document.body?.setAttribute("dir", direction);
};

export const useLocaleStore = defineStore("locale", {
  state: () => ({
    current: DEFAULT_LOCALE,
    tenantDefault: DEFAULT_LOCALE,
    hydrated: false,
    userOverridden: false,
  }),
  getters: {
    isRtl(state) {
      return getLocaleDirection(state.current) === "rtl";
    },
  },
  actions: {
    bootstrap(options = {}) {
      if (this.hydrated) {
        if (options.tenantDefault) this.setTenantDefault(options.tenantDefault);
        return;
      }

      // Only an EXPLICIT tenant default counts: normalising an absent one
      // to "en" made it always truthy, so the browser locale (fr/ar for
      // most Moroccan visitors) was never reached.
      const tenantDefault = options.tenantDefault
        ? normalizeLocale(options.tenantDefault)
        : "";
      const rawStored = readStoredLocale();
      const stored = rawStored ? normalizeLocale(rawStored) : "";
      const browser = detectBrowserLocale();
      const next = stored || tenantDefault || browser || DEFAULT_LOCALE;

      this.tenantDefault = tenantDefault || DEFAULT_LOCALE;
      this.current = normalizeLocale(next);
      this.userOverridden = Boolean(stored);
      this.hydrated = true;
      applyDocumentLocale(this.current);
      ensureLocale(this.current).catch(() => {});
    },
    setTenantDefault(locale) {
      // No tenant language known yet (meta missing/failed): keep the
      // stored/browser locale instead of forcing English.
      if (!locale) return;
      const next = normalizeLocale(locale);
      this.tenantDefault = next;
      if (!this.userOverridden) {
        this.current = next;
        applyDocumentLocale(this.current);
        ensureLocale(this.current).catch(() => {});
      }
    },
    setLocale(locale, options = {}) {
      const resolved = normalizeLocale(locale);
      this.current = resolved;
      if (options.userOverride !== false) {
        this.userOverridden = true;
      }
      if (options.persist !== false) {
        writeStoredLocale(resolved);
      }
      applyDocumentLocale(resolved);
    },
  },
});
