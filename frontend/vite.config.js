import { defineConfig } from "vite";
import vue from "@vitejs/plugin-vue";
import { VitePWA } from "vite-plugin-pwa";

export default defineConfig({
  plugins: [
    vue(),
    VitePWA({
      strategies: "injectManifest",
      srcDir: "src",
      filename: "sw.js",
      // usePushNotifications.js registers '/sw.js' manually — no auto-registration needed.
      injectRegister: null,
      // manifest-loader.js + backend serve the per-persona manifests — skip injection.
      manifest: false,
      injectManifest: {
        injectionPoint: "self.__WB_MANIFEST",
        // Wave D-C bundle split: precache ONLY the shell + entry/vendor +
        // driver route + CSS/icons. Everything else (owner/admin/waiter/
        // customer pages, Sentry, Leaflet, non-driver locales) is runtime-
        // cached on first use (sw.js CacheFirst for hashed /assets/), so a
        // driver phone on low-end Android does not download the whole
        // 4.25 MB app to start work. Driver first load target <1 MB.
        globPatterns: [
          "index.html",
          "assets/index-*.js",
          "assets/vendor-vue-*.js",
          "assets/vendor-http-*.js",
          "assets/DriverPage-*.js",
          "assets/PlainLayout-*.js",
          "assets/messages-ary-*.js",
          "assets/messages-fr-*.js",
          "assets/*.css",
          "*.{ico,png,svg}",
        ],
      },
      // Never activate in dev — push infra is prod-only.
      devOptions: { enabled: false },
    }),
  ],
  // Dev-only dependency pre-bundling. Pin esbuild's target to esnext so it does
  // NOT try to lower modern syntax (destructuring, etc.) to Vite's default
  // "modules" baseline (chrome87/es2020/…): esbuild 0.28.x — pinned via the
  // `overrides` below for a CVE fix — regressed that lowering and aborts dep
  // optimization with "Transforming destructuring … is not supported yet",
  // which crashes `vite dev` on startup (the browser is modern; no lowering is
  // needed here anyway, and `build.target` is already esnext).
  optimizeDeps: {
    esbuildOptions: {
      target: "esnext",
    },
  },
  // Dev server (agent-skills audit 16 Dec 2026, P0): the stock
  // `npm run dev` MUST talk to a LOCAL backend only. It previously proxied
  // /api to a live production tenant and bound 0.0.0.0, so a plain dev run
  // browsed/ordered/wrote analytics against production from the whole LAN.
  // Pointing dev at a remote tenant is now an explicit opt-in:
  //   VITE_DEV_API_TARGET=https://<tenant-host> npm run dev
  //   VITE_DEV_HOST=0.0.0.0 npm run dev   (LAN exposure, deliberate only)
  server: {
    host: process.env.VITE_DEV_HOST || "127.0.0.1",
    port: 5180,
    proxy: {
      // Local target: preserve the browser Host (<tenant>.localhost) so
      // django-tenants resolves the tenant schema; rewriting Origin/Host to
      // 127.0.0.1 lands every request in the public schema (login 404s).
      // Remote opt-in target: rewrite to the tenant host as before.
      '/api': {
        target: process.env.VITE_DEV_API_TARGET || 'http://127.0.0.1:8000',
        changeOrigin: Boolean(process.env.VITE_DEV_API_TARGET) &&
          !/^https?:\/\/(127\.0\.0\.1|localhost)(:\d+)?$/.test(process.env.VITE_DEV_API_TARGET),
        secure: true,
        cookieDomainRewrite: 'localhost',
      },
      '/api-auth': {
        target: process.env.VITE_DEV_API_TARGET || 'http://127.0.0.1:8000',
        changeOrigin: Boolean(process.env.VITE_DEV_API_TARGET) &&
          !/^https?:\/\/(127\.0\.0\.1|localhost)(:\d+)?$/.test(process.env.VITE_DEV_API_TARGET),
        secure: true,
      },
    },
  },
  build: {
    // Target modern browsers — smaller bundles, no legacy transforms
    target: 'esnext',
    // Raise warning threshold slightly; our vendor chunk is intentionally large
    chunkSizeWarningLimit: 600,
    rollupOptions: {
      output: {
        // Split vendor code from app code so browser caches them independently.
        // Function form lets us isolate large, stable packages (Sentry, Leaflet)
        // into their own named chunks so app-code deploys don't bust their cache.
        manualChunks(id) {
          if (id.includes('/node_modules/@sentry/')) return 'vendor-sentry';
          if (id.includes('/node_modules/leaflet/')) return 'vendor-leaflet';
          if (
            id.includes('/node_modules/vue/') ||
            id.includes('/node_modules/vue-router/') ||
            id.includes('/node_modules/pinia/')
          ) return 'vendor-vue';
          if (id.includes('/node_modules/axios/')) return 'vendor-http';
        },
      },
    },
  },
  test: {
    environment: "jsdom",
    globals: true,
    include: ["src/**/*.{test,spec}.{js,ts}"],
    setupFiles: [],
  },
});
