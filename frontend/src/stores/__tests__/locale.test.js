/**
 * Locale store bootstrap precedence (gap hunt A, 15 Dec 2026): an absent
 * tenant default must not normalise to "en" and shadow the browser locale
 * (fr/ar for most Moroccan visitors), and setTenantDefault(undefined)
 * must not force English over a stored/browser choice.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { setActivePinia, createPinia } from "pinia";
import { useLocaleStore } from "../locale";

vi.mock("../../i18n/localeLoader", () => ({
  ensureLocale: vi.fn(() => Promise.resolve()),
  catalog: {},
  getMessages: () => ({}),
}));

const setBrowserLanguages = (languages) => {
  Object.defineProperty(window.navigator, "languages", {
    value: languages,
    configurable: true,
  });
};

describe("useLocaleStore bootstrap", () => {
  beforeEach(() => {
    localStorage.clear();
    setActivePinia(createPinia());
  });
  afterEach(() => setBrowserLanguages(["en-US"]));

  it("uses the browser locale when no tenant default is known", () => {
    setBrowserLanguages(["fr-MA", "ar-MA"]);
    const store = useLocaleStore();
    store.bootstrap();
    expect(store.current).toBe("fr");
  });

  it("unsupported browser language falls back to French, not English", () => {
    setBrowserLanguages(["de-DE", "es-ES"]);
    const store = useLocaleStore();
    store.bootstrap();
    expect(store.current).toBe("fr");
  });

  it("explicit tenant default wins over browser", () => {
    setBrowserLanguages(["fr-MA"]);
    const store = useLocaleStore();
    store.bootstrap({ tenantDefault: "ar" });
    expect(store.current).toBe("ar");
  });

  it("setTenantDefault(undefined) keeps the current locale", () => {
    setBrowserLanguages(["fr-MA"]);
    const store = useLocaleStore();
    store.bootstrap();
    store.setTenantDefault(undefined);
    expect(store.current).toBe("fr");
    store.setTenantDefault("ar");
    expect(store.current).toBe("ar");
  });

  it("stored user choice wins over tenant default", () => {
    setBrowserLanguages(["en-US"]);
    localStorage.setItem(
      `resto.locale:${window.location.hostname || "default"}`,
      "ar",
    );
    const store = useLocaleStore();
    store.bootstrap({ tenantDefault: "fr" });
    expect(store.current).toBe("ar");
    store.setTenantDefault("fr");
    expect(store.current).toBe("ar");
  });
});
