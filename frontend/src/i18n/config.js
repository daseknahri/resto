// Morocco-first: French is the default + missing-key fallback (backend
// default flipped to FR in langfr d8018578; FE now matches). Stored user
// choice and tenant language still win in stores/locale.js bootstrap.
export const DEFAULT_LOCALE = "fr";

export const LOCALE_OPTIONS = [
  { code: "en", label: "English", nativeLabel: "EN", dir: "ltr" },
  { code: "fr", label: "French", nativeLabel: "FR", dir: "ltr" },
  { code: "ar", label: "Arabic", nativeLabel: "عربي", dir: "rtl" },
];

// Wave D-C: Darija (ary) is a DRIVER-facing locale. Its catalog covers the
// driver namespaces and merges over French at runtime, so it is offered on
// driver screens only (not the customer language switcher) until the full
// catalog exists. Reversible default (spec decision 6 pending): French
// first on driver home, Darija one tap away.
export const DRIVER_LOCALE_OPTIONS = [
  { code: "fr", label: "French", nativeLabel: "FR", dir: "ltr" },
  { code: "ary", label: "Darija", nativeLabel: "الدارجة", dir: "rtl" },
  { code: "ar", label: "Arabic", nativeLabel: "عربي", dir: "rtl" },
  { code: "en", label: "English", nativeLabel: "EN", dir: "ltr" },
];
export const DRIVER_DEFAULT_LOCALE = "fr";

// Darija owner catalog (16 Dec 2026): owner screens offer Darija (ary merges
// over FR, so untranslated owner strings fall back to French). Customer
// switcher stays en/fr/ar until the full catalog + native check land.
export const OWNER_LOCALE_OPTIONS = [
  { code: "fr", label: "French", nativeLabel: "FR", dir: "ltr" },
  { code: "ary", label: "Darija", nativeLabel: "الدارجة", dir: "rtl" },
  { code: "ar", label: "Arabic", nativeLabel: "عربي", dir: "rtl" },
  { code: "en", label: "English", nativeLabel: "EN", dir: "ltr" },
];

const ALL_OPTIONS = [...LOCALE_OPTIONS, ...DRIVER_LOCALE_OPTIONS, ...OWNER_LOCALE_OPTIONS];
const SUPPORTED = new Set(ALL_OPTIONS.map((option) => option.code));
const RTL = new Set(ALL_OPTIONS.filter((option) => option.dir === "rtl").map((option) => option.code));

export const normalizeLocale = (value) => {
  const raw = String(value || "").trim().toLowerCase();
  if (!raw) return DEFAULT_LOCALE;
  const primary = raw.split(/[-_]/)[0];
  return SUPPORTED.has(primary) ? primary : DEFAULT_LOCALE;
};

export const getLocaleOption = (value) => {
  const code = normalizeLocale(value);
  return ALL_OPTIONS.find((option) => option.code === code) || LOCALE_OPTIONS.find((option) => option.code === DEFAULT_LOCALE) || LOCALE_OPTIONS[0];
};

export const getLocaleDirection = (value) => (RTL.has(normalizeLocale(value)) ? "rtl" : "ltr");

export const detectBrowserLocale = () => {
  if (typeof navigator === "undefined") return DEFAULT_LOCALE;
  const candidates = Array.isArray(navigator.languages) && navigator.languages.length
    ? navigator.languages
    : [navigator.language];
  const resolved = candidates.find(Boolean);
  return normalizeLocale(resolved);
};
