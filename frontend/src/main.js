import { createApp } from "vue";
import { createPinia } from "pinia";
import App from "./App.vue";
import router from "./router";
import { useLocaleStore } from "./stores/locale";
import { primeOwnerTheme } from "./composables/useOwnerTheme";
import { initSentry } from "./lib/sentry";
import { ensureLocale } from "./i18n/localeLoader";
import { shouldNormalizeDevHost } from "./lib/runtimeHost";
import { DEFAULT_LOCALE, DRIVER_DEFAULT_LOCALE } from "./i18n/config";
import { getDriverLang } from "./lib/driverPrefs";
import "./styles/tailwind.css";

const normalizeDevHost = () => {
  if (typeof window === "undefined") return;
  if (!shouldNormalizeDevHost(window.location)) return;
  const apiBase = import.meta.env.VITE_API_BASE_URL || import.meta.env.VITE_ADMIN_API_BASE_URL;
  if (!apiBase) return;
  try {
    const targetHost = new URL(apiBase).hostname;
    if (!targetHost || targetHost === "localhost" || !targetHost.endsWith(".localhost")) return;
    const targetUrl = `${window.location.protocol}//${targetHost}:${window.location.port}${window.location.pathname}${window.location.search}${window.location.hash}`;
    window.location.replace(targetUrl);
  } catch {
    // Ignore malformed env URL and keep current host.
  }
};

normalizeDevHost();

// Pre-paint the owner color scheme before mount to avoid a flash of the wrong
// theme on hard reloads of owner pages (no-op on non-owner routes).
if (typeof window !== "undefined") {
  primeOwnerTheme(window.location.pathname);
}

const pinia = createPinia();
const app = createApp(App);
app.use(pinia);
app.use(router);

const localeStore = useLocaleStore(pinia);
// Driver English-flash fix (zero-risk, default unchanged): on /driver the
// first paint uses the stored driver language, else the existing driver
// default (French), instead of bootstrapping English and flipping after
// mount. A stored global locale still wins inside bootstrap().
const isDriverRoute =
  typeof window !== "undefined" && /(^|\/)driver\/?$/.test(window.location.pathname);
localeStore.bootstrap(
  isDriverRoute
    ? { tenantDefault: getDriverLang() || DRIVER_DEFAULT_LOCALE }
    : {},
);

// Load the FR fallback catalog (DEFAULT_LOCALE) + the active locale in
// parallel before mount so:
//   1. The missing-key fallback (catalog[DEFAULT_LOCALE] in useI18n /
//      translate / localeLoader.getMessages) is French, never raw keys or
//      English leaking into a FR/AR screen.
//   2. Visitors see their language immediately without a locale-switch flash.
// Chunks are fetched in parallel; mount waits for them. A failed chunk
// fetch (flaky network) is swallowed and can retry on next switch.
// EN still loads for en (the UI itself) and ar (AR merges over EN as its
// clone base in localeLoader); fr/ary need no EN chunk on first load.
const needsEnBase = !["fr", "ary"].includes(localeStore.current);
await Promise.all([
  ensureLocale(DEFAULT_LOCALE),
  needsEnBase ? ensureLocale("en") : Promise.resolve(),
  localeStore.current !== DEFAULT_LOCALE && localeStore.current !== "en"
    ? ensureLocale(localeStore.current)
    : Promise.resolve(),
]).catch(() => {});

initSentry(app);
app.mount("#app");
