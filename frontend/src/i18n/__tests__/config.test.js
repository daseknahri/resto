/**
 * Morocco-first locale default (UX big pass 29 Dec 2026, lane D4):
 * DEFAULT_LOCALE is fr, unknown/empty locales normalise to fr (the
 * missing-key fallback in useI18n/translate/localeLoader), and ary
 * (Darija) is RTL. Stored choice + tenant language still win in the
 * locale store bootstrap (see stores/__tests__/locale.test.js).
 */
import { describe, it, expect } from "vitest";
import {
  DEFAULT_LOCALE,
  normalizeLocale,
  getLocaleDirection,
  getLocaleOption,
} from "../config";

describe("i18n config default", () => {
  it("defaults to French", () => {
    expect(DEFAULT_LOCALE).toBe("fr");
    expect(normalizeLocale("")).toBe("fr");
    expect(normalizeLocale(undefined)).toBe("fr");
    expect(normalizeLocale("de-DE")).toBe("fr");
    expect(getLocaleOption("xx").code).toBe("fr");
  });

  it("keeps supported locales, incl. ary RTL", () => {
    expect(normalizeLocale("en-US")).toBe("en");
    expect(normalizeLocale("ar-MA")).toBe("ar");
    expect(normalizeLocale("ary")).toBe("ary");
    expect(getLocaleDirection("ary")).toBe("rtl");
    expect(getLocaleDirection("ar")).toBe("rtl");
    expect(getLocaleDirection("fr")).toBe("ltr");
  });
});
