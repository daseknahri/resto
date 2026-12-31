/* global console, process */
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { fileURLToPath } from "node:url";
import rawArabicMessages from "../src/i18n/messages-ar.js";
import rawEnglishMessages from "../src/i18n/messages-en.js";
import rawFrenchMessages from "../src/i18n/messages-fr.js";
import rawDarijaMessages from "../src/i18n/messages-ary.js";

const __filename = fileURLToPath(import.meta.url);
const __dirname = resolve(__filename, "..");
const projectRoot = resolve(__dirname, "..");

const isPlainObject = (value) => Boolean(value) && typeof value === "object" && !Array.isArray(value);

const flatten = (value, prefix = "") => {
  if (!isPlainObject(value)) return [];
  return Object.entries(value).flatMap(([key, item]) => {
    const path = prefix ? `${prefix}.${key}` : key;
    if (isPlainObject(item)) return flatten(item, path);
    return [[path, item]];
  });
};

const flattenLocale = (locale) => Object.fromEntries(flatten(locale));

// Single source of truth per locale (FE-1): the runtime files ARE the catalogs.
// EN (messages-en.js) is both the runtime EN and the parity source; FR
// (messages-fr.js) and AR (messages-ar.js) are checked for completeness against it.
const rawEnglish = flattenLocale(rawEnglishMessages);
const rawArabic = flattenLocale(rawArabicMessages);
const rawFrench = flattenLocale(rawFrenchMessages);

// AR runtime = clone-of-EN + sparse overrides, so it can never self-report a gap;
// diff the RAW hand-maintained AR source against the EN source of truth directly.
const missingArabic = Object.keys(rawEnglish).filter((key) => !(key in rawArabic));
// French has NO merge-fallback (unlike Arabic, which is overlaid onto a clone of
// EN) — a missing FR key renders as a raw key token in the UI, so it must fail.
const missingFrench = Object.keys(rawEnglish).filter((key) => !(key in rawFrench));
const brokenArabic = Object.entries(rawArabic).filter(
  ([, value]) =>
    typeof value === "string" &&
    (value.includes("????") || /[ØÙÂ][^\s]*/.test(value)),
);

// FR ASCII-only convention (OWNER-DECISION #12): French text is de-accented by
// convention to avoid mojibake. Flag any accented Latin letter (e-acute, a-grave,
// c-cedilla, o-circumflex, oe-ligature ...) or de-accenting typographic
// punctuation (guillemets, curly quotes, ellipsis) that slips into a FR string
// VALUE. Scoped to FR ONLY -- Arabic (messages-ar.js) is legitimately non-ASCII
// and is untouched here -- and deliberately narrow: emoji, em-/en-dashes, arrows,
// bullets, middle dot, degree and math signs are NOT flagged.
const FR_DEACCENT_PUNCT = new Set([
  "«", "»", "‹", "›", // guillemets  << >> < >
  "‘", "’", "“", "”", "‚", "„", // curly quotes
  "…", // ellipsis
]);
const FR_LIGATURES = new Set([
  "œ", "Œ", "æ", "Æ", // oe OE ae AE
  "ø", "Ø", "ß", // o-slash O-slash sharp-s
]);
const isAccentedLatin = (ch) => {
  if (FR_LIGATURES.has(ch)) return true;
  // A precomposed accented Latin letter NFD-decomposes to an ASCII base letter
  // plus one or more combining marks (e-acute -> "e" + U+0301), so the decomposed
  // form is longer than one code unit and starts with [A-Za-z]. Plain ASCII and
  // non-Latin (Arabic, emoji, dashes, symbols) do not match.
  const decomposed = ch.normalize("NFD");
  return decomposed.length > 1 && /^[A-Za-z]/.test(decomposed);
};
const isDeAccentingChar = (ch) => isAccentedLatin(ch) || FR_DEACCENT_PUNCT.has(ch);
// Wave D-C: driver namespaces carry PROPER French accents; the ASCII-only
// convention still governs every other namespace. 31 Dec 2026:
// confirmCentre.* joined them (accents are correctness; same words,
// accented) -- the rest of the FR catalog stays de-accented until its
// own reviewed re-accent batch, so do not half-accent other namespaces.
const DRIVER_NS = ["driver.", "driverOffer.", "driverDocs.", "driverRides.", "driverAssign."];
const isDriverKey = (key) => DRIVER_NS.some((ns) => key.startsWith(ns));
const ACCENTED_FR_NS = [...DRIVER_NS, "confirmCentre."];
const isAccentedFrKey = (key) => ACCENTED_FR_NS.some((ns) => key.startsWith(ns));
const frNonAscii = Object.entries(rawFrench)
  .filter(([key]) => !isAccentedFrKey(key))
  .map(([key, value]) => {
    if (typeof value !== "string") return null;
    const offenders = [...new Set([...value].filter(isDeAccentingChar))];
    return offenders.length ? { key, chars: offenders.join(" "), value } : null;
  })
  .filter(Boolean);

const sourceFiles = [
  resolve(projectRoot, "src/i18n/messages-en.js"),
  resolve(projectRoot, "src/i18n/messages-fr.js"),
  resolve(projectRoot, "src/i18n/messages-ar.js"),
  resolve(projectRoot, "src/i18n/config.js"),
];

const sourceIssues = sourceFiles.flatMap((filePath) => {
  const text = readFileSync(filePath, "utf8");
  const issues = [];
  if (/\?\?\?\?/.test(text)) {
    issues.push(`${filePath}: contains placeholder question-mark translations`);
  }
  if (/[\u00D8\u00D9\u00C2][^\s]*/.test(text)) {
    issues.push(`${filePath}: contains mojibake-like sequences`);
  }
  return issues;
});

// Placeholder parity + empty values: a present-but-blank string renders an
// empty button, and a dropped {count}/{name} silently loses information.
// Arabic plural simplifications legitimately drop a repeated {count}
// (one/other collapsed into one form) — allowlisted by key.
const PLACEHOLDER_ALLOW = new Set([
  "ownerOrders.newOrderNotifTitle_one",
  "ownerOrders.customerTrustRatings_one",
  "orderStatus.findMyOrderItems",
  "directory.ratingCount",
  "revenueChart.orders",
]);
const placeholders = (s) =>
  typeof s === "string" ? [...s.matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort() : [];
const localeIssues = (name, locale) =>
  Object.entries(locale).flatMap(([key, value]) => {
    const issues = [];
    if (typeof value === "string" && !value.trim() && String(rawEnglish[key] || "").trim()) {
      issues.push(`${name} empty: ${key}`);
    }
    if (
      key in rawEnglish &&
      !PLACEHOLDER_ALLOW.has(key) &&
      JSON.stringify(placeholders(value)) !== JSON.stringify(placeholders(rawEnglish[key]))
    ) {
      issues.push(`${name} placeholders: ${key}`);
    }
    return issues;
  });
const placeholderIssues = [
  ...localeIssues("fr", rawFrench),
  ...localeIssues("ar", rawArabic),
  ...localeIssues("ary", flattenLocale(rawDarijaMessages)),
];
console.log(`Placeholder/empty issues: ${placeholderIssues.length}`);
placeholderIssues.slice(0, 50).forEach((issue) => console.log(`- ${issue}`));

console.log(`French missing keys: ${missingFrench.length}`);
if (missingFrench.length) {
  console.log("Missing French keys:");
  missingFrench.slice(0, 50).forEach((key) => console.log(`- ${key}`));
}
console.log(`French non-ASCII (accented) values: ${frNonAscii.length}`);
if (frNonAscii.length) {
  console.log(
    "French must be ASCII-only (de-accented) by convention. De-accent these value(s):",
  );
  frNonAscii
    .slice(0, 50)
    .forEach(({ key, chars, value }) => console.log(`- ${key}  [${chars}]  "${value}"`));
}
// Wave D-C: Darija (ary) must cover every driver-namespace key + the
// common keys driver screens use; the rest falls back to French by design.
const rawDarija = flattenLocale(rawDarijaMessages);
const ARY_COMMON = ["language", "loading", "cancel", "rateNStars", "skipToMain",
  "opensInNewTab", "retry", "close", "confirm", "call", "location", "refresh",
  "back", "save", "done", "dismiss"];
// Driver-facing apiClient error codes must be Darija too (21 Dec 2026):
// a Darija driver must never get French for papers/proof/GPS refusals.
const ARY_API_CLIENT = ["papersIncomplete", "papersExpired",
  "pendingApproval", "driverSuspended", "driverNotApproved",
  "driverOffline", "proofPhotoGpsRequired", "proofPhotoGpsTooFar",
  "proofPhotoReused", "cashShortReasonRequired", "gpsMockLocation",
  "gpsAccuracyTooLow", "gpsTeleport", "badReturnCode", "pickupCodeLocked"]
  .map((k) => `apiClient.${k}`);
const missingDarija = Object.keys(rawEnglish).filter(
  (key) => (isDriverKey(key) || ARY_API_CLIENT.includes(key)
    || ARY_COMMON.includes(key.replace("common.", "")) && key.startsWith("common."))
    && !(key in rawDarija));
console.log(`Darija (driver) missing keys: ${missingDarija.length}`);
// Darija owner core (16 Dec 2026): nav/menu-builder/help/analytics/thermal/
// photo-import must stay translated; the rest of the owner surface falls
// back to French by design until the native checker pass.
const ARY_OWNER_NS = ["ownerLayout.", "ownerSections.", "ownerMenuBuilder.",
  "ownerHelp.", "menuAnalytics.", "thermal.", "photoImport."];
const missingDarijaOwner = Object.keys(rawEnglish).filter(
  (key) => ARY_OWNER_NS.some((ns) => key.startsWith(ns)) && !(key in rawDarija));
console.log(`Darija (owner core) missing keys: ${missingDarijaOwner.length}`);
if (missingDarijaOwner.length) {
  missingDarijaOwner.slice(0, 50).forEach((key) => console.log(`- ${key}`));
}
if (missingDarija.length) {
  missingDarija.slice(0, 50).forEach((key) => console.log(`- ${key}`));
}
console.log(`Arabic missing keys: ${missingArabic.length}`);
console.log(`Arabic broken strings: ${brokenArabic.length}`);
console.log(`Arabic source issues: ${sourceIssues.length}`);

if (missingArabic.length) {
  console.log("Missing Arabic keys:");
  missingArabic.slice(0, 50).forEach((key) => console.log(`- ${key}`));
}

if (brokenArabic.length) {
  console.log("Broken Arabic strings:");
  brokenArabic.slice(0, 50).forEach(([key, value]) => console.log(`- ${key}: ${value}`));
}

if (sourceIssues.length) {
  console.log("Arabic source issues:");
  sourceIssues.slice(0, 50).forEach((issue) => console.log(`- ${issue}`));
}

if (
  missingArabic.length ||
  missingFrench.length ||
  brokenArabic.length ||
  sourceIssues.length ||
  frNonAscii.length ||
  missingDarija.length ||
  missingDarijaOwner.length ||
  placeholderIssues.length
) {
  process.exitCode = 1;
} else {
  console.log("Locale verification passed (FR complete, ASCII-only outside driver+confirmCentre namespaces; AR complete; Darija driver+owner-core complete).");
}
